from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.config.cofre import CofreMemoria
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web.app import criar_app
from falso.exemplos import debito_valido

SEGREDO = "segredo-teste"
BRASILIA = timezone(timedelta(hours=-3))


@pytest.fixture
def ctx(tmp_path, receita):
    cofre = CofreMemoria()

    def fabrica(config, credenciais):
        transporte = receita.transporte()
        return ClienteReceita(config, GerenteToken(credenciais, transporte), transporte)

    relogio = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA)  # noqa: E731
    app = criar_app(tmp_path, cofre, fabrica, relogio=relogio)
    cliente = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    cliente.headers["X-CSRF-Token"] = token
    return cliente, token, tmp_path


def configurar(cliente, token):
    r = cliente.post(
        "/configuracao",
        data={"ambiente": "prr-apuracao-cbs", "cnpj_base": "12345678", "client_id": "id-teste",
              "client_secret": SEGREDO, "csrf_token": token},
    )
    assert r.status_code == 200


def abrir(cliente, token, api="debitos", confirmar="sim"):
    dados = {"csrf_token": token}
    if confirmar:
        dados["confirmar"] = confirmar
    return cliente.post(f"/consultas/{api}", data=dados)


def test_consultas_sem_configuracao_orienta(ctx):
    cliente, _, _ = ctx
    r = cliente.get("/consultas")
    assert r.status_code == 200 and "configure" in r.text.lower()


def test_abrir_consulta_pelo_formulario(ctx):
    cliente, token, _ = ctx
    configurar(cliente, token)
    r = abrir(cliente, token)
    assert r.status_code == 200 and "TQ-" in r.text
    assert "Restam 3 de 4" in cliente.get("/consultas").text


def test_abrir_sem_confirmar_retorna_422(ctx, receita):
    cliente, token, _ = ctx
    configurar(cliente, token)
    assert abrir(cliente, token, confirmar="").status_code == 422
    assert receita.consultas_por_api == {}


def test_abrir_sem_csrf_retorna_403(ctx):
    cliente, token, _ = ctx
    configurar(cliente, token)
    sem = TestClient(cliente.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/consultas/debitos", data={"confirmar": "sim"}).status_code == 403


def test_cota_esgotada_retorna_409_sem_chamar_a_rede(ctx, receita):
    cliente, token, _ = ctx
    configurar(cliente, token)
    for _ in range(4):
        assert abrir(cliente, token).status_code == 200
    r = abrir(cliente, token)
    assert r.status_code == 409 and "meia-noite" in r.text
    assert receita.consultas_por_api["debitos"] == 4


@pytest.mark.parametrize("api", ["xyz", "pcont", "rad"])
def test_api_invalida_retorna_422(ctx, api):
    cliente, token, _ = ctx
    configurar(cliente, token)
    assert abrir(cliente, token, api=api).status_code == 422


def test_atualizar_baixa_arquivo_concluido(ctx, receita):
    cliente, token, pasta = ctx
    configurar(cliente, token)
    tiquete = "TQ-00000001"
    abrir(cliente, token)
    receita.concluir(tiquete, debito_valido(tiquete))
    r = cliente.post("/consultas/atualizar")
    assert r.json() == {"ok": True, "atualizadas": 1}
    assert (pasta / "arquivos" / "debitos" / f"{tiquete}.json").exists()
    assert "CONCLUIDA" in cliente.get("/consultas").text


def test_atualizar_sem_csrf_retorna_403(ctx):
    cliente, token, _ = ctx
    sem = TestClient(cliente.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/consultas/atualizar").status_code == 403


def test_pagina_mostra_aviso_semanal(ctx):
    cliente, token, _ = ctx
    configurar(cliente, token)
    assert "pelo menos uma vez por semana" in cliente.get("/consultas").text


def test_pagina_nao_contem_url_assinada_nem_secret(ctx, receita):
    cliente, token, _ = ctx
    configurar(cliente, token)
    abrir(cliente, token)
    receita.concluir("TQ-00000001", debito_valido())
    cliente.post("/consultas/atualizar")
    for texto in (cliente.get("/consultas").text, abrir(cliente, token, api="creditos").text):
        assert "storage.falso" not in texto and "segredo-temporario" not in texto
        assert SEGREDO not in texto


def test_abrir_redireciona_para_nao_repetir_o_post(ctx):
    cliente, token, _ = ctx
    configurar(cliente, token)
    r = cliente.post("/consultas/debitos", data={"csrf_token": token, "confirmar": "sim"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/consultas?aberta=TQ-")

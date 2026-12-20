from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.config.cofre import CofreMemoria
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.esquemas import calcular_dv
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.recebido.ingestao import Recebido
from apuracao_cbs.web.app import criar_app
from falso.exemplos import debito_valido

BRASILIA = timezone(timedelta(hours=-3))
RAIZ = "12345678"
LOJA = "123456780002" + calcular_dv("123456780002")
IGREJA = "123456780001" + calcular_dv("123456780001")


def chave(cnpj):
    return "35" + "2611" + cnpj + "55" + "001" + "000000001" + "1" + "12345678" + "0"


@pytest.fixture
def ctx(tmp_path, receita):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None,
                    relogio=lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    c.headers["X-CSRF-Token"] = token
    c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": RAIZ, "client_id": "id-teste",
                                   "client_secret": "segredo-teste", "csrf_token": token})
    banco = Banco(tmp_path / "dados.db")
    return c, token, ServicoImportacao(banco), Recebido(banco, "prr-apuracao-cbs")


def cadastrar(svc, nome_loja="Livraria Um"):
    svc.importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"], [
        {"cnpj": IGREJA, "nome": "Igreja Matriz", "tipo": "igreja", "vende": "N"},
        {"cnpj": LOJA, "nome": nome_loja, "tipo": "loja", "vende": "S"}], "e.csv", RAIZ)


# ---------------- estabelecimentos ----------------
def test_lista_estabelecimentos_e_conta_com_atividade_comercial(ctx):
    c, token, svc, _ = ctx
    cadastrar(svc)
    t = c.get("/estabelecimentos").text
    assert "Igreja Matriz" in t and "Livraria Um" in t and "Com atividade comercial: 1" in t and "Sem atividade comercial: 1" in t


def test_editar_estabelecimento_e_redireciona(ctx):
    c, token, svc, _ = ctx
    cadastrar(svc)
    r = c.post(f"/estabelecimentos/{LOJA}", data={"csrf_token": token, "nome": "Livraria Nova", "tipo": "loja",
                                                  "vende": "N", "enquadramento_imunidade": "nenhum", "ativo": "S"},
               follow_redirects=False)
    assert r.status_code == 303
    assert svc.ler("estabelecimentos", RAIZ)[1]["nome"] == "Livraria Nova" and svc.ler("estabelecimentos", RAIZ)[1]["vende"] == "N"
    assert "Sem atividade comercial: 2" in c.get("/estabelecimentos").text


def test_editar_invalido_retorna_422_sem_gravar(ctx):
    c, token, svc, _ = ctx
    cadastrar(svc)
    r = c.post(f"/estabelecimentos/{LOJA}", data={"csrf_token": token, "nome": "x", "tipo": "banca", "vende": "S"})
    assert r.status_code == 422 and "tipo" in r.text
    assert svc.ler("estabelecimentos", RAIZ)[1]["tipo"] == "loja"


def test_editar_sem_csrf_ou_inexistente(ctx):
    c, token, svc, _ = ctx
    cadastrar(svc)
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert sem.post(f"/estabelecimentos/{LOJA}", data={"nome": "x", "tipo": "loja", "vende": "S"}).status_code == 403
    outro = "123456780009" + calcular_dv("123456780009")
    assert c.post(f"/estabelecimentos/{outro}", data={"csrf_token": token, "nome": "x", "tipo": "loja", "vende": "S"}).status_code == 404
    assert c.post("/estabelecimentos/nao-e-cnpj", data={"csrf_token": token, "nome": "x", "tipo": "loja", "vende": "S"}).status_code == 404


def test_nome_do_estabelecimento_e_escapado(ctx):
    c, token, svc, _ = ctx
    cadastrar(svc, nome_loja="<script>alert(1)</script>")
    t = c.get("/estabelecimentos").text
    assert "<script>alert(1)</script>" not in t and "&lt;script&gt;" in t


# ---------------- conciliação ----------------
def preparar(svc, rec, contab="10,50"):
    cadastrar(svc)
    d = debito_valido()
    d["apuracao"][0]["debitos"][0].update(chave=chave(LOJA))
    d["apuracao"][0]["debitos"][0]["cbs"] = {"apurado": 10.5, "saldoDevedor": 10.5}
    rec.ingerir("debitos", RAIZ, d)
    svc.importar("lancamentos_cbs", ["competencia", "tipo", "valor", "cnpj"],
                 [{"competencia": "2026-11", "tipo": "debito", "valor": contab, "cnpj": LOJA}], "l.csv", RAIZ, substituir=True)


def test_conciliacao_mostra_confere_e_valores_em_reais(ctx):
    c, token, svc, rec = ctx
    preparar(svc, rec)
    t = c.get("/conciliacao").text
    assert "2026-11" in t and "confere" in t.lower() and "10,50" in t and "R$" not in t
    assert "Livraria Um" in t  # débitos por filial com o nome do cadastro


def test_conciliacao_mostra_diferenca(ctx):
    c, token, svc, rec = ctx
    preparar(svc, rec, contab="12,00")
    t = c.get("/conciliacao").text
    assert "diferença" in t.lower() and "1,50" in t


def test_conciliacao_vazia_orienta(ctx):
    c, *_ = ctx
    t = c.get("/conciliacao").text
    assert "Consulte" in t or "consulte" in t


def test_base_de_credito_invalida_e_ignorada(ctx):
    c, token, svc, rec = ctx
    assert c.get("/conciliacao?base=qualquer").status_code == 200


def test_reprocessar_exige_csrf_e_redireciona(ctx):
    c, token, *_ = ctx
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/conciliacao/reprocessar").status_code == 403
    r = c.post("/conciliacao/reprocessar", data={"csrf_token": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/conciliacao?reprocessado=")


def test_sem_configuracao_orienta(tmp_path):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    assert "configure" in c.get("/conciliacao").text.lower() and "configure" in c.get("/estabelecimentos").text.lower()


def test_consulta_concluida_alimenta_a_conciliacao_pela_tela(tmp_path, receita):
    from apuracao_cbs.rfb.cliente import ClienteReceita
    from apuracao_cbs.rfb.token import GerenteToken

    def fabrica(config, cred):
        t = receita.transporte()
        return ClienteReceita(config, GerenteToken(cred, t), t)

    app = criar_app(tmp_path, CofreMemoria(), fabrica, relogio=lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    c.headers["X-CSRF-Token"] = token
    c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": RAIZ, "client_id": "id-teste",
                                   "client_secret": "segredo-teste", "csrf_token": token})
    c.post("/consultas/debitos", data={"csrf_token": token, "confirmar": "sim"})
    d = debito_valido("TQ-00000001")
    d["apuracao"][0]["debitos"][0]["chave"] = chave(LOJA)
    receita.concluir("TQ-00000001", d)
    c.post("/consultas/atualizar")
    texto = c.get("/conciliacao").text
    assert "2026-11" in texto and "10,50" in texto and "R$" not in texto and "só na Receita" in texto.replace("so_receita", "só na Receita")


def test_conciliacao_mostra_ultima_consulta_e_o_aviso_de_janela(ctx):
    c, token, svc, rec = ctx
    t = c.get("/conciliacao").text
    assert "janela" in t.lower() and "nenhuma consulta concluída" in t.lower()


# ---------------- visual comum ----------------
@pytest.mark.parametrize("tela", ["/", "/consultas", "/darf", "/importar", "/estabelecimentos", "/conciliacao", "/simulador"])
def test_telas_usam_o_estilo_local_sem_cdn_e_sem_cifrao(ctx, tela):
    c, *_ = ctx
    t = c.get(tela).text
    assert "--navy-900" in t and 'class="topo"' in t  # CSS comum incluído na própria página
    assert "cdn." not in t and "googleapis" not in t and "<script src=" not in t
    assert "R$" not in t

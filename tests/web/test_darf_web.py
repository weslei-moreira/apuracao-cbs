from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.config.cofre import CofreMemoria
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web.app import criar_app
from falso.exemplos import darf_pcont_valido, darf_rad_valido

SEGREDO = "segredo-teste"
BRASILIA = timezone(timedelta(hours=-3))
CHAVE_A = "35250905062033000260550018643570591375693811"
CHAVE_B = "35250905062033000260550018643570591375655555"


def montar_app(tmp_path, handler_ou_receita):
    transporte_de = (lambda: handler_ou_receita.transporte()) if hasattr(handler_ou_receita, "transporte") else (lambda: httpx.MockTransport(handler_ou_receita))

    def fabrica(config, credenciais):
        t = transporte_de()
        return ClienteReceita(config, GerenteToken(credenciais, t), t)

    relogio = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA)  # noqa: E731
    app = criar_app(tmp_path, CofreMemoria(), fabrica, relogio=relogio)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    c.headers["X-CSRF-Token"] = token
    r = c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": "12345678",
                                       "client_id": "id-teste", "client_secret": SEGREDO, "csrf_token": token})
    assert r.status_code == 200
    return c, token


@pytest.fixture
def ctx(tmp_path, receita):
    cliente, token = montar_app(tmp_path, receita)
    return cliente, token, tmp_path


def pcont(c, token, **campos):
    dados = {"csrf_token": token, "confirmar": "sim", "pa": "08/2026", "opcao": "total"}
    dados.update(campos)
    return c.post("/darf/pcont", data={k: v for k, v in dados.items() if v is not None})


def rad(c, token, **campos):
    dados = {"csrf_token": token, "confirmar": "sim", "chaves": CHAVE_A, "opcao": "total"}
    dados.update(campos)
    return c.post("/darf/rad", data={k: v for k, v in dados.items() if v is not None})


def test_darf_sem_configuracao_orienta(tmp_path, receita):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None)
    assert "configure" in TestClient(app, base_url="http://127.0.0.1:8765").get("/darf").text.lower()


def test_gerar_pcont_total(ctx, receita):
    c, token, _ = ctx
    r = pcont(c, token)
    assert r.status_code == 200 and "TQ-00000001" in r.text
    assert receita.corpos[-1] == ("pcont", {"urlRetorno": "", "pa": "08/2026", "opcaoPagamento": "PAGAMENTO_TOTAL"})


def test_pcont_parcial_aceita_formato_brasileiro(ctx, receita):
    c, token, _ = ctx
    assert pcont(c, token, opcao="parcial", valor="1.500,75").status_code == 200
    assert receita.corpos[-1][1]["valorDarfParcial"] == 1500.75


def test_pcont_sem_confirmar_ou_csrf(ctx, receita):
    c, token, _ = ctx
    assert pcont(c, token, confirmar=None).status_code == 422
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/darf/pcont", data={"pa": "08/2026", "opcao": "total", "confirmar": "sim"}).status_code == 403
    assert receita.corpos == []


@pytest.mark.parametrize("campos,trecho", [
    ({"pa": "13/2026"}, "período de apuração"),
    ({"opcao": "parcial"}, "valor parcial"),
    ({"opcao": "parcial", "valor": "abc"}, "número"),
    ({"opcao": "parcial", "valor": "10,123"}, "2 casas"),
    ({"opcao": "estranha"}, "opção"),
])
def test_pcont_entrada_invalida_nao_chega_na_receita(ctx, receita, campos, trecho):
    c, token, _ = ctx
    r = pcont(c, token, **campos)
    assert r.status_code == 422 and trecho in r.text
    assert receita.corpos == []


def test_gerar_rad_com_chaves_em_linhas_e_virgulas(ctx, receita):
    c, token, _ = ctx
    r = rad(c, token, chaves=f"{CHAVE_A}\n{CHAVE_B}, ", opcao="parcial", valores="10,00\n1.000,00")
    assert r.status_code == 200
    corpo = receita.corpos[-1][1]
    assert corpo["chaveDFE"] == [CHAVE_A, CHAVE_B] and corpo["valorDarfParcial"] == [10.0, 1000.0]


@pytest.mark.parametrize("campos,trecho", [
    ({"chaves": f"{CHAVE_A}\n{CHAVE_A}"}, "duplicadas"),
    ({"chaves": "123"}, "44 dígitos"),
    ({"chaves": ""}, "pelo menos 1"),
    ({"chaves": "\n".join(f"{i:044d}" for i in range(100))}, "99"),
    ({"chaves": f"{CHAVE_A}\n{CHAVE_B}", "opcao": "parcial", "valores": "10,00"}, "um valor para cada chave"),
])
def test_rad_entrada_invalida(ctx, receita, campos, trecho):
    c, token, _ = ctx
    r = rad(c, token, **campos)
    assert r.status_code == 422 and trecho in r.text
    assert receita.corpos == []


def test_pedido_duplicado_retorna_409(ctx, receita):
    c, token, _ = ctx
    assert pcont(c, token).status_code == 200
    r = pcont(c, token)
    assert r.status_code == 409 and "pedido igual" in r.text.lower()
    assert len(receita.corpos) == 1


def test_detalhe_mostra_pix_barras_vencimento_e_valores(ctx, receita):
    c, token, _ = ctx
    pcont(c, token)
    receita.concluir("TQ-00000001", darf_pcont_valido("TQ-00000001"))
    c.post("/consultas/atualizar")
    texto = c.get("/darf/1").text
    for esperado in ("chave-pix-ficticia", "85870000001512345678901234567890123456789012", "13/08/2026", "1.536,10", "1.500,75"):
        assert esperado in texto
    assert "só gera o DARF" in texto
    assert 'href="https://api.receitafederal.gov.br/darf/ficticio.pdf"' in texto


def test_detalhe_de_retorno_com_erro_de_negocio(ctx, receita):
    c, token, _ = ctx
    rad(c, token)
    receita.concluir("TQ-00000001", {"tiqueteSolicitacao": "TQ-00000001", "cdRetorno": "CNPJ_NAO_ADQUIRENTE",
                                     "mensagem": "CNPJ não é o adquirente do documento fiscal"})
    c.post("/consultas/atualizar")
    texto = c.get("/darf/1").text
    assert "adquirente" in texto.lower() and "chave-pix" not in texto


def test_detalhe_de_situacao_erro_traduz_o_codigo(ctx, receita):
    c, token, _ = ctx
    pcont(c, token)
    receita.situacoes["TQ-00000001"] = "ERRO"
    c.post("/consultas/atualizar")
    assert "Erro da Receita: ERRO." in c.get("/darf/1").text


def test_link_do_pdf_so_vira_link_se_for_https(ctx, receita):
    c, token, _ = ctx
    pcont(c, token)
    arquivo = darf_pcont_valido("TQ-00000001")
    arquivo["darf"]["linkDarfPDF"] = "javascript:alert(1)"
    receita.concluir("TQ-00000001", arquivo)
    c.post("/consultas/atualizar")
    assert 'href="javascript:' not in c.get("/darf/1").text


def test_detalhe_de_consulta_comum_ou_inexistente_retorna_404(ctx):
    c, token, _ = ctx
    c.post("/consultas/debitos", data={"csrf_token": token, "confirmar": "sim"})
    assert c.get("/darf/1").status_code == 404
    assert c.get("/darf/999").status_code == 404


def test_paginas_de_darf_nao_vazam_secret_nem_url_assinada(ctx, receita):
    c, token, _ = ctx
    pcont(c, token)
    receita.concluir("TQ-00000001", darf_pcont_valido("TQ-00000001"))
    c.post("/consultas/atualizar")
    for texto in (c.get("/darf").text, c.get("/darf/1").text, pcont(c, token, pa="13/2026").text):
        assert SEGREDO not in texto and "storage.falso" not in texto and "segredo-temporario" not in texto


def test_falha_de_rede_no_darf_marca_incerta(tmp_path, receita):
    def handler(req):
        if "/pcont/" in req.url.path:
            raise httpx.ConnectError("sem resposta")
        return receita._tratar(req)

    c, token = montar_app(tmp_path, handler)
    r = c.post("/darf/pcont", data={"csrf_token": token, "confirmar": "sim", "pa": "08/2026", "opcao": "total"},
               follow_redirects=False)
    assert r.status_code == 303
    pagina = c.get(r.headers["location"]).text
    assert "INCERTA" in pagina and "confira no portal" in pagina.lower()


def test_link_https_de_fora_do_gov_br_nao_vira_link(ctx, receita):
    c, token, _ = ctx
    pcont(c, token)
    arquivo = darf_pcont_valido("TQ-00000001")
    arquivo["darf"]["linkDarfPDF"] = "https://site-falso.example.com/darf.pdf"
    receita.concluir("TQ-00000001", arquivo)
    c.post("/consultas/atualizar")
    assert "site-falso.example.com" not in c.get("/darf/1").text.split('<script>')[0].replace("difere do formato", "")
    assert 'href="https://site-falso' not in c.get("/darf/1").text


def test_darf_gerado_sem_blocos_nao_mostra_campos_vazios(ctx, receita):
    c, token, _ = ctx
    rad(c, token)
    receita.concluir("TQ-00000001", {"tiqueteSolicitacao": "TQ-00000001", "cdRetorno": "DARF_GERADO"})
    c.post("/consultas/atualizar")
    texto = c.get("/darf/1").text
    assert "<dd></dd>" not in texto and "R$" not in texto
    assert "não trouxe" in texto.lower()


def test_recusa_da_receita_mostra_motivo_traduzido_e_nao_trava(tmp_path, receita):
    def handler(req):
        if "/pcont/" in req.url.path:
            return httpx.Response(400, json={"codigoErro": "PA_SEM_SALDO_DEVEDOR", "mensagemErro": "x"})
        return receita._tratar(req)

    c, token = montar_app(tmp_path, handler)
    r = c.post("/darf/pcont", data={"csrf_token": token, "confirmar": "sim", "pa": "08/2026", "opcao": "total"})
    assert r.status_code == 422 and "saldo devedor" in r.text.lower()
    assert "INCERTA" not in c.get("/darf").text


def test_descartar_incerta_pela_tela(tmp_path, receita):
    def handler(req):
        if "/pcont/" in req.url.path:
            raise httpx.ConnectError("sem resposta")
        return receita._tratar(req)

    c, token = montar_app(tmp_path, handler)
    c.post("/darf/pcont", data={"csrf_token": token, "confirmar": "sim", "pa": "08/2026", "opcao": "total"})
    assert "INCERTA" in c.get("/darf/1").text
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/darf/1/descartar", data={"confirmar": "sim"}).status_code == 403
    r = c.post("/darf/1/descartar", data={"csrf_token": token, "confirmar": "sim"})
    assert r.status_code == 200 and "DESCARTADA" in r.text


def test_erro_no_pcont_mantem_o_que_foi_digitado(ctx):
    c, token, _ = ctx
    r = pcont(c, token, pa="13/2026", opcao="parcial", valor="1.500,75")
    assert r.status_code == 422
    assert 'value="13/2026"' in r.text and 'value="1.500,75"' in r.text
    assert '<option value="parcial" selected>' in r.text
    assert 'name="confirmar" value="sim" required checked' not in r.text and "checked" not in r.text  # confirmação sempre desmarcada


def test_erro_no_rad_mantem_chaves_e_valores_e_escapa(ctx):
    c, token, _ = ctx
    chaves = f"{CHAVE_A}\n{CHAVE_B}"
    r = rad(c, token, chaves=chaves, opcao="parcial", valores="10,00")
    assert r.status_code == 422 and CHAVE_A in r.text and CHAVE_B in r.text and "10,00" in r.text
    assert '<option value="parcial" selected>' in r.text
    hostil = pcont(c, token, pa='"><script>alert(1)</script>')
    assert "<script>alert(1)</script>" not in hostil.text and "&lt;script&gt;" in hostil.text


def test_detalhe_mostra_valor_parcial_em_reais(ctx, receita):
    c, token, _ = ctx
    pcont(c, token, opcao="parcial", valor="1.500,75")
    texto = c.get("/darf/1").text
    assert "1.500,75" in texto and "1500.75" not in texto and "R$" not in texto


def test_detalhe_do_rad_parcial_mostra_o_valor_de_cada_chave(ctx):
    c, token, _ = ctx
    rad(c, token, chaves=f"{CHAVE_A}\n{CHAVE_B}", opcao="parcial", valores="10,00\n1.000,00")
    texto = c.get("/darf/1").text
    assert "10,00" in texto and "1.000,00" in texto and "R$" not in texto

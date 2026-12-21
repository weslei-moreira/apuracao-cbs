import json
import re
from html import unescape
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.config.cofre import CofreMemoria, Credenciais
from apuracao_cbs.databricks.cliente import ClienteDatabricks, ErroDatabricks, entre_crases
from apuracao_cbs.databricks.conexao import ID_TOKEN_PESSOAL, ConexaoDatabricks, carregar_conexao
from apuracao_cbs.databricks.entidades import montar, separar, sugerir_colunas, sugerir_tipo
from apuracao_cbs.importacao.esquemas import calcular_dv
from apuracao_cbs.web.app import criar_app

HOST = "https://adb-1.2.azuredatabricks.net"
TOKEN = "token-de-teste-123"
RAIZ = "12345678"


def cnpj(ordem):
    base = f"{RAIZ}{ordem:04d}"
    return base + calcular_dv(base)


SEDE, LOJA, SELS = cnpj(1), cnpj(2), cnpj(3)
COLUNAS = ["nrDocumento", "Nome", "Tipo", "Status", "Matriz_Venda", "Codigo"]
LINHAS = [
    [SEDE, "Associação Exemplo", "Associação / Missão (Campo)", "1", "1"],
    [LOJA, "Loja do sistema", "Entidade Lojas", "1", "0"],
    [LOJA, "Associação Exemplo - Loja Centro", "Entidade Lojas", "1", "1"],
    [SELS, "SELS Exemplo", "SELS", "0", "1"],
    ["12345678000100", "Documento errado", "Loja", "1", "1"],
]


class DatabricksFalso:
    def __init__(self):
        self.pedidos, self.sqls, self.escopos = [], [], []
        self.resposta_sql = None
        self.linhas = LINHAS
        self.regras = []  # (trecho do SQL, linhas devolvidas), antes das respostas padrão

    def __call__(self, req):
        self.pedidos.append(req)
        if req.url.path == "/oidc/v1/token":
            self.escopos.append(parse_qs(req.content.decode())["scope"][0])
            certo = httpx.BasicAuth("sp-id", "sp-secret")._auth_header
            if req.headers["authorization"] != certo:
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": TOKEN})
        if req.headers["authorization"] != f"Bearer {TOKEN}":
            return httpx.Response(401, json={})
        if self.resposta_sql is not None:
            return self.resposta_sql
        corpo = json.loads(req.content)
        sql = corpo["statement"]
        self.sqls.append(corpo)
        dados = next((d for t, d in self.regras if t in sql), None)
        if isinstance(dados, str):
            return httpx.Response(200, json={"status": {"state": "FAILED", "error": {"message": dados}}})
        if dados is not None:
            pass
        elif "system.information_schema.catalogs" in sql:
            dados = [["catalogo_a"], ["catalogo_b"]]
        elif "information_schema.tables" in sql:
            dados = [["esq", "entidade"], ["esq", "venda"]]
        elif "information_schema.columns" in sql:
            dados = [[c] for c in COLUNAS]
        elif sql == "SELECT 1":
            dados = [["1"]]
        else:
            dados = self.linhas
        return httpx.Response(200, json={"status": {"state": "SUCCEEDED"}, "manifest": {}, "result": {"data_array": dados}})


@pytest.fixture
def falso():
    return DatabricksFalso()


@pytest.fixture
def web(tmp_path, falso):
    cofre = CofreMemoria()
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None,
                    cofre_databricks=cofre, transporte_databricks=httpx.MockTransport(falso))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers["X-CSRF-Token"] = app.state.csrf_token
    c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": RAIZ, "client_id": "id", "client_secret": "s"})
    return c, cofre, tmp_path


def conectar(c, **muda):
    return c.post("/databricks/conexao", data={"host": HOST, "warehouse_id": "/sql/1.0/warehouses/abc123",
                                               "modo": "token", "segredo": TOKEN, **muda})


def pedir(c, follow_redirects=True, **muda):
    if muda.get("acao") == "importar" and "conferido" not in muda:
        conferencia = pedir(c, **{**muda, "acao": "conferir"}).text
        muda["conferido"] = unescape(re.search(r'name="conferido" value="([^"]*)"', conferencia)[1])
    return c.post("/importar/databricks", data={
        "catalogo": "catalogo_a", "tabela": "esq.entidade", "col_cnpj": "nrDocumento", "col_nome": "Nome",
        "col_tipo": "Tipo", "col_situacao": "Status", "col_principal": "Matriz_Venda", **muda}, follow_redirects=follow_redirects)


def cadastro(tmp_path):
    from apuracao_cbs.dados.banco import Banco
    from apuracao_cbs.importacao.servico import ServicoImportacao
    return ServicoImportacao(Banco(tmp_path / "dados.db"))


# ---------------- conexão e cliente ----------------
def test_host_e_warehouse_normalizados():
    x = ConexaoDatabricks(host="ADB-1.2.azuredatabricks.net/?o=1", warehouse_id="/sql/1.0/warehouses/abc123")
    assert (x.host, x.warehouse_id) == (HOST, "abc123")


@pytest.mark.parametrize("host", ["http://adb-1.azuredatabricks.net", "https://exemplo.com", "https://azuredatabricks.net.exemplo.com",
                                  "https://exemplo.com/adb.azuredatabricks.net", "https://u:p@adb-1.azuredatabricks.net", "https://a..azuredatabricks.net", ""])
def test_host_fora_do_databricks_e_recusado(host):
    with pytest.raises(ValueError):
        ConexaoDatabricks(host=host, warehouse_id="abc")


def test_id_e_secret_pedem_token_so_de_leitura(falso):
    c = ClienteDatabricks(ConexaoDatabricks(host=HOST, warehouse_id="abc"), Credenciais("sp-id", "sp-secret"), httpx.MockTransport(falso))
    assert c.catalogos() == ["catalogo_a", "catalogo_b"]
    c.testar()
    assert falso.escopos == ["sql:read:restricted-query"]  # um token só, reaproveitado


def test_token_e_reaproveitado_entre_pedidos_e_renovado_ao_vencer(web, falso, monkeypatch):
    c, *_ = web
    conectar(c, modo="servico", client_id="sp-id", segredo="sp-secret")
    for _ in range(3):
        assert c.post("/databricks/testar").json()["ok"] is True
    assert len(falso.escopos) == 1
    import apuracao_cbs.databricks.cliente as modulo
    agora = modulo.time.monotonic()
    monkeypatch.setattr(modulo.time, "monotonic", lambda: agora + 7200)
    assert c.post("/databricks/testar").json()["ok"] is True and len(falso.escopos) == 2


@pytest.mark.parametrize("resposta,trecho", [
    (httpx.Response(200, json={"status": {"state": "CANCELED"}}), "ligando"),
    (httpx.Response(200, json={"status": {"state": "FAILED", "error": {"message": "TABLE_NOT_FOUND"}}}), "TABLE_NOT_FOUND"),
    (httpx.Response(200, json={"status": {"state": "SUCCEEDED"}, "manifest": {"truncated": True}}), "grande demais"),
    (httpx.Response(403), "permissão"), (httpx.Response(302, headers={"location": "https://exemplo.com"}), "HTTP 302"),
    (httpx.Response(200, text="<html>"), "inesperada"),
])
def test_erros_viram_mensagem_em_portugues(falso, resposta, trecho):
    falso.resposta_sql = resposta
    c = ClienteDatabricks(ConexaoDatabricks(host=HOST, warehouse_id="abc"), Credenciais(ID_TOKEN_PESSOAL, TOKEN), httpx.MockTransport(falso))
    with pytest.raises(ErroDatabricks, match=trecho) as e:
        c.testar()
    assert TOKEN not in str(e.value)


def test_nome_vai_entre_crases_e_nao_escapa():
    assert entre_crases("a`; DROP TABLE x") == "`a``; DROP TABLE x`"


# ---------------- entidades ----------------
def test_montar_junta_repetidas_e_prefere_a_linha_principal():
    for linhas in (LINHAS, LINHAS[::-1]):
        r = montar(linhas)
        por = {e["cnpj"]: e for e in r.entidades}
        assert r.linhas == 5 and set(por) == {SEDE, LOJA, SELS} and r.cnpjs_invalidos == ["12345678000100"]
        assert por[LOJA]["nome"] == "Associação Exemplo - Loja Centro" and (por[LOJA]["tipo"], por[LOJA]["vende"]) == ("loja", "S")
        assert (por[SEDE]["tipo"], por[SEDE]["vende"]) == ("outro", "N")
        assert (por[SELS]["tipo"], por[SELS]["vende"], por[SELS]["ativo"]) == ("sels", "S", "N")
        assert all(e["enquadramento_imunidade"] == "" for e in r.entidades)


@pytest.mark.parametrize("textos,tipo", [
    (("Escola / Colégio",), "escola"), (("Entidade Igrejas",), "igreja"), (("Região Educação",), "escola"),
    (("Associação / Missão (Campo)", "Loja X"), "outro"), (("", "NT Store Exemplo"), "loja"), (("qualquer",), None),
    (("ADRA Regional", "Núcleo Exemplo"), "assistencia"), (("Entidade Assistencia Social",), "assistencia"),
    (("Creches, Lares e Asilos",), "assistencia"), (("Loja", "ADRA Exemplo"), "loja"), (("Quadra Exemplo",), None)])
def test_sugerir_tipo(textos, tipo):
    assert sugerir_tipo(*textos) == tipo


def test_sugerir_colunas_pelo_nome():
    assert sugerir_colunas(COLUNAS) == {"cnpj": "nrDocumento", "nome": "Nome", "tipo": "Tipo", "situacao": "Status", "principal": "Matriz_Venda", "codigo": "Codigo"}


def test_separar_preserva_o_que_foi_editado_a_mao():
    nova = montar(LINHAS).entidades
    velho = {"cnpj": LOJA, "nome": "Antigo", "tipo": "outro", "vende": "N", "enquadramento_imunidade": "religiosa", "ativo": "S"}
    novas, mudadas = separar(nova, [velho], atualizar=False)
    assert LOJA not in {e["cnpj"] for e in novas} and mudadas == []
    _, mudadas = separar(nova, [velho], atualizar=True)
    assert mudadas == [{**velho, "nome": "Associação Exemplo - Loja Centro", "antes": "Antigo (ativo: S)"}]


def test_atualizar_nao_troca_o_que_a_tabela_nao_informa():
    lida = montar([[LOJA, None, "Loja", None, None]]).entidades
    assert (lida[0]["nome"], lida[0]["ativo"]) == (LOJA, "S")  # padrão só para CNPJ novo
    velho = {"cnpj": LOJA, "nome": "Loja Centro", "tipo": "loja", "vende": "S", "enquadramento_imunidade": None, "ativo": "N"}
    assert separar(lida, [velho], atualizar=True) == ([], [])


def test_situacao_vem_da_linha_principal():
    e = montar([[LOJA, "A", "Loja", "1", "0"], [LOJA, "B", "Loja", "Baixada", "1"]]).entidades[0]
    assert (e["nome"], e["ativo"]) == ("B", "N")


# ---------------- telas ----------------
def test_mudar_a_escolha_depois_de_conferir_nao_grava(web):
    c, _, pasta = web
    conectar(c)
    conferido = unescape(re.search(r'name="conferido" value="([^"]*)"', pedir(c).text)[1])
    r = pedir(c, acao="importar", conferido=conferido, atualizar="sim")
    assert r.status_code == 409 and "mudou depois da conferência" in r.text
    assert cadastro(pasta).ler("estabelecimentos", RAIZ) == []


def test_token_com_caractere_invisivel_e_recusado(web):
    r = conectar(web[0], segredo=TOKEN + "\u200b")
    assert r.status_code == 422 and "invisível" in r.text and web[1].ler() is None


def test_token_fica_no_cofre_e_nunca_em_arquivo_ou_tela(web):
    c, cofre, pasta = web
    r = conectar(c)
    assert r.status_code == 200 and "Conexão com o Databricks salva" in r.text and TOKEN not in r.text
    assert cofre.ler() == Credenciais(ID_TOKEN_PESSOAL, TOKEN)
    assert all(TOKEN.encode() not in a.read_bytes() for a in pasta.rglob("*") if a.is_file())
    assert c.post("/databricks/testar").json()["ok"] is True


def test_segredo_em_branco_so_mantem_no_mesmo_endereco_e_modo(web):
    c, cofre, _ = web
    conectar(c)
    assert conectar(c, segredo="", warehouse_id="novo").status_code == 200
    assert conectar(c, segredo="", host="https://adb-9.9.azuredatabricks.net").status_code == 422
    assert conectar(c, segredo="", modo="servico", client_id="sp-id").status_code == 422
    assert cofre.ler().client_secret == TOKEN
    assert conectar(c, modo="servico", client_id="sp-id", segredo="sp-secret").status_code == 200
    assert c.post("/databricks/testar").json()["ok"] is True


def test_erro_de_conexao_mantem_o_digitado_e_nao_devolve_o_token(web):
    r = conectar(web[0], host="https://exemplo.com")
    assert r.status_code == 422 and "https://exemplo.com" in r.text and TOKEN not in r.text
    assert "Endereço do workspace inválido" in r.text


def test_remover_apaga_tudo(web):
    c, cofre, pasta = web
    conectar(c)
    assert "removida" in c.post("/databricks/remover").text
    assert cofre.ler() is None and carregar_conexao(pasta) is None


@pytest.mark.parametrize("rota", ["/databricks/conexao", "/databricks/testar", "/databricks/remover", "/importar/databricks"])
def test_post_sem_csrf_e_recusado(web, rota):
    assert TestClient(web[0].app, base_url="http://127.0.0.1:8765").post(rota, data={}).status_code == 403


def test_passo_a_passo_da_escolha(web, falso):
    c, *_ = web
    assert "Informe a conexão" in c.get("/importar/databricks").text
    conectar(c)
    c.get("/importar/databricks")
    assert falso.pedidos == []  # abrir a tela não liga o warehouse
    assert '<option value="catalogo_b">' in c.get("/importar/databricks?listar=1&catalogo=").text
    assert '<option value="esq.entidade" selected>' in c.get("/importar/databricks?catalogo=catalogo_a").text
    t = c.get("/importar/databricks?catalogo=catalogo_a&tabela=esq.entidade").text
    assert '<option value="nrDocumento" selected>' in t and "--navy-900" in t and "R$" not in t


def test_conferir_nao_grava_e_importar_grava(web, falso):
    c, _, pasta = web
    conectar(c)
    r = pedir(c, acao="conferir")
    assert r.status_code == 200 and "Nada foi gravado" in r.text and "3 novo(s)" in r.text and "12345678000100" in r.text
    assert cadastro(pasta).ler("estabelecimentos", RAIZ) == []
    assert falso.sqls[-1]["parameters"] == [{"name": "raiz", "value": RAIZ}] and falso.sqls[-1]["statement"].startswith("SELECT ")
    r = pedir(c, acao="importar")
    assert r.status_code == 200 and "3 incluído(s) e 0 atualizado(s)" in r.text
    assert {e["cnpj"] for e in cadastro(pasta).ler("estabelecimentos", RAIZ)} == {SEDE, LOJA, SELS}
    assert "Tabela padrão" in c.get("/importar/databricks").text
    assert "0 incluído(s)" in pedir(c, acao="importar").text  # repetir não duplica


def test_reimportar_atualizando_preserva_a_classificacao(web):
    c, _, pasta = web
    conectar(c)
    pedir(c, acao="importar")
    c.post(f"/estabelecimentos/{LOJA}", data={"nome": "Nome manual", "tipo": "loja", "vende": "N",
                                             "enquadramento_imunidade": "religiosa", "ativo": "S"})
    pedir(c, acao="importar", atualizar="sim")
    e = {x["cnpj"]: x for x in cadastro(pasta).ler("estabelecimentos", RAIZ)}[LOJA]
    assert (e["nome"], e["vende"], e["enquadramento_imunidade"]) == ("Associação Exemplo - Loja Centro", "N", "religiosa")


def test_sem_cnpj_da_raiz_avisa(web, falso):
    conectar(web[0])
    falso.linhas = []
    r = pedir(web[0], acao="importar")
    assert r.status_code == 422 and "Nenhum CNPJ válido" in r.text


def test_token_recusado_mostra_mensagem(web):
    conectar(web[0], segredo="vencido")
    r = pedir(web[0])
    assert r.status_code == 502 and "vencido" not in r.text.replace("ter vencido", "") and "recusou" in r.text


def test_assistencia_nao_vende_e_pode_ser_escolhida_no_cadastro(web, falso):
    c, *_ = web
    conectar(c)
    falso.regras.append(("startswith", [[SEDE, "Núcleo Exemplo", "ADRA Regional", "1", "1", "20"]]))
    pedir(c, acao="importar")
    t = c.get("/estabelecimentos").text
    assert '<option value="assistencia" selected>assistencia</option>' in t and '<option value="N" selected>N</option>' in t
    r = c.post(f"/estabelecimentos/{SEDE}", data={"nome": "Núcleo Exemplo", "tipo": "assistencia", "vende": "N",
                                                  "enquadramento_imunidade": "assistencia", "ativo": "S"})
    assert r.status_code == 200 and "Cadastro atualizado." in r.text
    assert r.text.count('<option value="assistencia" selected>') == 2

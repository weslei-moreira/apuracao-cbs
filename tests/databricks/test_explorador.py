import httpx
import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.databricks.acesso import AcessoDatabricks, negativa, situacao_de
from apuracao_cbs.databricks.explorador import ColunaTabela, modelos, so_leitura
from apuracao_cbs.web.explorador import _valor
from databricks.test_databricks import LOJA, TOKEN, conectar, falso, web  # noqa: F401 - fixtures

ALVO = {"catalogo": "catalogo_a", "esquema": "esq", "tabela": "entidade"}


class Respostas:
    """Troca só a consulta que interessa; o resto continua no Databricks falso."""

    def __init__(self, falso, regras):
        self.base, self.regras, self.sqls = falso, regras, []
        falso.explorar = self

    def __call__(self, req):
        import json
        if req.url.path.endswith("/statements") and req.headers["authorization"] == f"Bearer {TOKEN}":
            corpo = json.loads(req.content)
            self.sqls.append(corpo)
            for trecho, dados in self.regras:
                if trecho in corpo["statement"]:
                    if isinstance(dados, str):
                        return httpx.Response(200, json={"status": {"state": "FAILED", "error": {"message": dados}}})
                    manifesto = {}
                    if isinstance(dados, dict):
                        dados, manifesto = dados["linhas"], {"schema": {"columns": dados["colunas"]}}
                    return httpx.Response(200, json={"status": {"state": "SUCCEEDED"}, "manifest": manifesto, "result": {"data_array": dados}})
        return self.base(req)


@pytest.fixture
def ex(web, monkeypatch):  # noqa: F811
    regras = [
        ("segredo_digitado", {"colunas": [{"name": "valor", "type_name": "DECIMAL"}, {"name": "codigo", "type_name": "INT"}, {"name": "<b>n</b>", "type_name": "STRING"}],
                              "linhas": [["1225600.00", "4321", "<i>x</i>"]] * 501}),
        ("coluna_errada", "[UNRESOLVED_COLUMN] coluna_errada"),
        ("COUNT(*) FROM `catalogo_a`.`esq`.`pesada`", "tempo esgotado"),
        ("MIN(table_name)", [["fechado", "x"]]),
        ("GROUP BY 1", [["catalogo_a", "1234"]]),
        ("system.information_schema.columns", [["catalogo_b", "esq", "nota", "", "doc", "nr_cnpj"]]),
        ("system.information_schema.tables", [["catalogo_b", "esq", "nota", "VIEW", "<b>nota</b>"]]),
        ("full_data_type", [["nrDocumento", "string", "documento"], ["Nome", "string", None]]),
        ("information_schema.tables", [["catalogo_a", "esq", "entidade", "VIEW", None], ["catalogo_a", "esq", "vazia", "VIEW", None]]),
        ("COUNT(*)", [["1234567"]]),
        ("`fechado`.`x`", "[INSUFFICIENT_PERMISSIONS] User does not have USE CATALOG on Catalog 'catalogo_b'."),
        ("`vazia` LIMIT 1", []), ("`negada` LIMIT 1", "[INSUFFICIENT_PERMISSIONS] sem SELECT"),
        ("SELECT 1 FROM", [["1"]]),
        ("AS c0", [[LOJA, "<script>x</script>"], [None, "B"]]),
    ]
    c, cofre, pasta = web
    conectar(c)
    import apuracao_cbs.databricks.cliente as cliente
    original = cliente.httpx.Client
    holder = {"pasta": pasta}

    def novo(transport=None, **k):
        r = holder.setdefault("r", Respostas(transport.handler, regras))
        return original(transport=httpx.MockTransport(r), **k)

    monkeypatch.setattr(cliente.httpx, "Client", novo)
    c.post("/databricks/explorador", data={"ligar": "sim"})
    return c, holder


def test_vem_desligado_e_nao_responde(web):  # noqa: F811
    c, *_ = web
    conectar(c)
    assert 'href="/explorador"' not in c.get("/").text
    assert c.get("/explorador?listar=1", follow_redirects=False).status_code == 303
    assert c.post("/explorador/verificar", data=ALVO).status_code == 403
    for r in (c.get("/explorador/consulta", follow_redirects=False), c.post("/explorador/consulta", data={"sql": "SELECT 1"}, follow_redirects=False)):
        assert r.status_code == 303


def test_ligar_persiste_ao_salvar_a_conexao_e_desliga(ex):
    c, _ = ex
    conectar(c, segredo="", warehouse_id="outro")
    assert 'href="/explorador"' in c.get("/").text
    c.post("/databricks/explorador", data={})
    assert 'href="/explorador"' not in c.get("/").text


def test_abrir_a_tela_nao_consulta(ex):
    c, h = ex
    assert "Comece por" in c.get("/explorador").text and "r" not in h


def test_catalogos_com_contagem_e_lista_de_tabelas(ex):
    c, _ = ex
    t = c.get("/explorador?listar=1").text
    assert "catalogo_a" in t and "1.234" in t and "catalogo_b" in t  # sem tabela visível também aparece
    t = c.get("/explorador?catalogo=catalogo_a").text
    assert "esq.entidade" in t and "esq.vazia" in t


def test_busca_por_tabela_e_coluna_usa_parametro_e_escapa(ex):
    c, h = ex
    t = c.get("/explorador", params={"termo": "cn'pj", "em": "tabela"}).text
    assert "catalogo_b" in t and "<b>nota</b>" not in t
    assert h["r"].sqls[-1]["parameters"] == [{"name": "termo", "value": "cn'pj"}] and "cn'pj" not in h["r"].sqls[-1]["statement"]
    assert "nr_cnpj" in c.get("/explorador", params={"termo": "cnpj", "em": "coluna"}).text


@pytest.mark.parametrize("tabela,contar,situacao,mensagem,linhas", [
    ("entidade", "", "tem", "tem dados", None), ("vazia", "", "vazia", "vazia", None),
    ("entidade", "1", "tem", "tem dados", 1234567), ("vazia", "1", "vazia", "vazia", 0),
    ("pesada", "1", "tem", "tem dados", None)])
def test_verificar(ex, tabela, contar, situacao, mensagem, linhas):
    r = ex[0].post("/explorador/verificar", data={**ALVO, "tabela": tabela, "contar": contar}).json()
    assert (r["situacao"], r["mensagem"], r.get("linhas")) == (situacao, mensagem, linhas)
    assert bool(r.get("contada_em")) == bool(contar)


def test_contagem_fica_guardada_e_aparece_na_lista_e_na_tabela(ex):
    c, h = ex
    for tabela in ("entidade", "vazia"):
        c.post("/explorador/verificar", data={**ALVO, "tabela": tabela, "contar": "1"})
    t = c.get("/explorador?catalogo=catalogo_a").text
    assert 'data-tabela="entidade" data-situacao="tem" data-linhas="1234567"' in t
    assert 'data-tabela="vazia" data-situacao="vazia" data-linhas="0"' in t
    assert "1.234.567 linha(s)" in c.get("/explorador", params=ALVO).text
    conectar(c)  # outra credencial: a contagem antiga não vale mais
    assert 'data-tabela="entidade" data-situacao="" data-linhas=""' in c.get("/explorador?catalogo=catalogo_a").text


def test_contar_e_por_pedido_nunca_automatico(ex):
    """A lista só oferece o botão; quem decide contar é o usuário (cada contagem lê a tabela inteira)."""
    c, h = ex
    t = c.get("/explorador?catalogo=catalogo_a").text
    assert 'id="contar_lista"' in t and "await consultar(d0, false)" in t and "Verificar o acesso às" in t
    assert not any("COUNT(*)" in q["statement"] for q in h["r"].sqls)
    pagina = c.get("/explorador", params=ALVO).text  # sem contagem guardada: não conta ao abrir
    assert "Contar as linhas</button>" in pagina and "contarTabela();" not in pagina.replace("contar?.addEventListener(\"click\", contarTabela);", "")
    assert not any("COUNT(*)" in q["statement"] for q in h["r"].sqls)
    c.post("/explorador/verificar", data={**ALVO, "contar": "1"})
    assert "Contar de novo</button>" in c.get("/explorador", params=ALVO).text


def test_pdf_so_dos_relatorios_sem_consulta_nem_amostra(ex):
    """“Gerar PDF” aparece nas listas e na tabela; a consulta SQL, a amostra de linhas e os controles ficam fora do papel."""
    c, _ = ex
    for url in ("/explorador?listar=1", "/explorador?catalogo=catalogo_a", "/explorador?vazias=1", "/explorador?termo=nota"):
        assert 'id="gerar_pdf"' in c.get(url).text, url
    assert 'id="gerar_pdf"' not in c.get("/explorador/consulta").text and 'id="gerar_pdf"' not in c.get("/explorador").text
    t = c.post("/explorador/amostra", data={**ALVO}).text
    assert 'id="gerar_pdf"' in t
    antes_amostra, depois = t.split('<div class="nao-imprime">\n<form method="post" action="/explorador/amostra">')
    amostra, resto = depois.split("<h3>Colunas")
    assert "Amostra (" in amostra and 'id="form_sql"' in amostra and "Colunas" not in amostra  # os dois blocos ficam dentro do que não imprime
    assert amostra.count("</div>") >= 2 and "@media print" in t and ".nao-imprime" in t


def test_acesso_leitura_e_nao_voce_le(ex):
    t = ex[0].get("/explorador?listar=1").text
    assert '"Acesso Leitura"' in t and "você lê" not in t and "Filtrar pelo nome" in t


def test_busca_por_tabela_tambem_acha_pelo_nome_do_esquema_ou_catalogo(ex):
    c, h = ex
    c.get("/explorador", params={"termo": "apm", "em": "tabela"})
    sql = h["r"].sqls[-1]["statement"]
    assert "table_schema" in sql and "lower(table_catalog)" in sql and "apm" not in sql


def test_tabelas_vazias_lista_so_o_verificado_sem_consultar(ex):
    c, h = ex
    for tabela in ("entidade", "vazia", "negada"):
        c.post("/explorador/verificar", data={**ALVO, "tabela": tabela, "contar": "1"})
    antes = len(h["r"].sqls)
    t = c.get("/explorador?vazias=1").text
    assert "esq.vazia" in t and "esq.entidade" not in t and "esq.negada" not in t and "3 até agora" in t
    assert len(h["r"].sqls) == antes


@pytest.mark.parametrize("sql", [
    "DELETE FROM a.b.c", "drop table a.b.c", "INSERT INTO a.b.c SELECT 1", "-- SELECT\nUPDATE a SET b = 1",
    "/* SELECT */ MERGE INTO a USING b", "SELECT 1; DROP TABLE a.b.c", "SELECT 1;; ", "BEGIN SELECT 1; END", "", " ; ", "-- só comentário",
    "EXECUTE IMMEDIATE 'DROP TABLE a'", "SELECT 1 " + "x" * 50_000])
def test_sql_que_nao_e_uma_leitura_nem_sai_do_computador(ex, sql):
    c, h = ex
    r = c.post("/explorador/consulta", data={"sql": sql, **ALVO})
    assert r.status_code == 502 and 'class="erro"' in r.text and "r" not in h


@pytest.mark.parametrize("sql,dentro", [
    ("SELECT 1", "SELECT 1"), ("  select ';' as x ;  ", "select ';' as x "), ("SELECT 1; -- fim; mesmo", "SELECT 1"),
    ("-- nota; aqui\nWITH a AS (SELECT 1) SELECT * FROM a -- fim", "-- nota; aqui\nWITH a AS (SELECT 1) SELECT * FROM a -- fim"),
    ("(SELECT `a;b` FROM t)", "(SELECT `a;b` FROM t)"),
    # WITH … INSERT é válido solto no Databricks; dentro da subconsulta vira erro de sintaxe
    ("WITH a AS (SELECT 1) INSERT INTO t SELECT * FROM a", "WITH a AS (SELECT 1) INSERT INTO t SELECT * FROM a")])
def test_leitura_vai_sempre_dentro_de_subconsulta_com_limite(sql, dentro):
    assert so_leitura(sql) == f"SELECT * FROM ({dentro}\n) AS consulta LIMIT 501"


def test_consulta_mostra_colunas_formata_escapa_e_nao_grava(ex):
    c, h = ex
    pasta = ex[1]["pasta"]
    r = c.post("/explorador/consulta", data={"sql": "SELECT segredo_digitado"})
    assert r.status_code == 200 and "Resultado (500 linha(s))" in r.text and "tem mais linhas" in r.text
    assert "1.225.600,00" in r.text and "<td class=\"n\">4321</td>" in r.text  # inteiro pode ser código: fica como veio
    assert "<i>x</i>" not in r.text and "&lt;i&gt;x&lt;/i&gt;" in r.text
    assert b"segredo_digitado" not in b"".join(p.read_bytes() for p in pasta.rglob("*") if p.is_file())


def test_consulta_pela_tabela_volta_para_ela_e_erro_aparece(ex):
    c, _ = ex
    t = c.post("/explorador/consulta", data={"sql": "SELECT segredo_digitado", **ALVO}).text
    assert "Resultado (" in t and "Preenchimento das colunas" in t and "Colunas (2)" in t
    r = c.post("/explorador/consulta", data={"sql": "SELECT coluna_errada", **ALVO})
    assert r.status_code == 502 and "UNRESOLVED_COLUMN" in r.text and "SELECT coluna_errada" in r.text


def test_consultas_prontas_escapam_nomes_e_passam_na_trava():
    colunas = [ColunaTabela("dt`x", "timestamp", ""), ColunaTabela("d'água", "string", "")]
    prontas = dict(modelos("c", "e", "t", colunas))
    assert list(prontas) == ["Primeiras linhas", "Preenchimento das colunas", "Linhas por mês"]
    assert "`dt``x`" in prontas["Linhas por mês"] and "'d\\'água', c1" in prontas["Preenchimento das colunas"]
    assert all(so_leitura(s) for s in prontas.values())
    assert list(dict(modelos("c", "e", "t", colunas[1:]))) == ["Primeiras linhas", "Preenchimento das colunas"]


@pytest.mark.parametrize("v,tipo,esperado", [
    ("1225600.00", "DECIMAL", "1.225.600,00"), ("-0.5", "double", "-0,5"), ("1.2256E6", "DOUBLE", "1.225.600"),
    ("4321", "DECIMAL", "4321"), ("4321", "INT", "4321"), ("NaN", "DOUBLE", "NaN"), ("1.5", "STRING", "1.5"), (None, "DOUBLE", "")])
def test_formato_brasileiro_so_para_numero_com_casas(v, tipo, esperado):
    assert _valor(v, tipo) == esperado


def test_amostra_limita_filtra_e_escapa(ex):
    c, h = ex
    r = c.post("/explorador/amostra", data={**ALVO, "coluna_filtro": "nrDocumento", "texto": LOJA})
    assert r.status_code == 200 and "Amostra (2 linha(s))" in r.text and "<script>x</script>" not in r.text and "None" not in r.text
    sql = h["r"].sqls[-1]
    assert sql["statement"].startswith("SELECT ") and sql["statement"].endswith("LIMIT 50") and LOJA not in sql["statement"]
    assert sql["parameters"] == [{"name": "texto", "value": LOJA}]
    assert c.post("/explorador/amostra", data={**ALVO, "texto": "x"}).status_code == 502  # texto sem coluna


@pytest.mark.parametrize("rota", ["/databricks/explorador", "/explorador/amostra", "/explorador/verificar", "/explorador/consulta"])
def test_post_sem_csrf(ex, rota):
    assert TestClient(ex[0].app, base_url="http://127.0.0.1:8765").post(rota, data=ALVO).status_code == 403


def test_negada_fica_guardada_e_marcada_na_lista(ex):
    c, _ = ex
    r = c.post("/explorador/verificar", data={**ALVO, "tabela": "negada"}).json()
    assert r == {"situacao": "negada", "alcance": "tabela", "mensagem": "sem permissão de leitura"}
    c.post("/explorador/verificar", data=ALVO)
    c.post("/explorador/verificar", data={**ALVO, "tabela": "vazia"})
    assert 'data-catalogo="catalogo_a" data-esquema="" data-tabela="" data-situacao="tem"' in c.get("/explorador?listar=1").text
    t = c.get("/explorador?catalogo=catalogo_a").text
    assert 'data-tabela="entidade" data-situacao="tem"' in t and 'data-tabela="vazia" data-situacao="vazia"' in t


def test_catalogo_inteiro_negado(ex):
    c, _ = ex
    r = c.post("/explorador/verificar", data={"catalogo": "catalogo_b"}).json()
    assert r["situacao"] == "negada" and r["alcance"] == "catalogo"
    assert 'data-tabela="nota" data-situacao="negada"' in c.get("/explorador?termo=nota").text


def test_trocar_a_conexao_esquece_o_que_foi_testado(ex):
    c, _ = ex
    c.post("/explorador/verificar", data=ALVO)
    conectar(c)
    assert 'data-tabela="entidade" data-situacao=""' in c.get("/explorador?catalogo=catalogo_a").text


@pytest.mark.parametrize("mensagem,alcance", [
    ("[TABLE_OR_VIEW_NOT_FOUND]", None),
    ("[INSUFFICIENT_PERMISSIONS] User does not have SELECT on Table 'cat.esq.t'.", "tabela"),
    ("[INSUFFICIENT_PERMISSIONS] User does not have USE SCHEMA on Schema 'cat.esq'. SQLSTATE: 42501", "esquema"),
    ("[INSUFFICIENT_PERMISSIONS] User does not have USE SCHEMA on Schema `cat`.`outro`.", "tabela"),
    ("PERMISSION_DENIED: User does not have USE CATALOG on Catalog 'cat'.", "catalogo"),
    ("PERMISSION_DENIED: User does not have USE CATALOG on Catalog 'outro'.", "tabela")])
def test_alcance_da_negativa(mensagem, alcance):
    assert negativa(mensagem, "cat", "esq") == alcance


def test_ler_uma_tabela_desfaz_a_negativa_do_esquema(tmp_path):
    a = AcessoDatabricks(Banco(tmp_path / "d.db"))
    a.gravar("c", "e", "t", "negada", "esquema")
    assert situacao_de(a.ler(), "c", "e", "outra") == "negada" and situacao_de(a.ler(), "c", "f", "x") == ""
    a.gravar("c", "e", "t", "tem")
    assert situacao_de(a.ler(), "c", "e", "outra") == "" and situacao_de(a.ler(), "c", "e", "t") == "tem"


def test_verificar_guarda_e_mostra_a_data_do_teste(ex):
    c, h = ex
    r = c.post("/explorador/verificar", data={**ALVO, "tabela": "vazia"}).json()
    assert len(r["testada_em"]) == 16
    for endereco in ("/explorador?vazias=1", "/explorador?catalogo=catalogo_a"):
        assert f'data-testada="{r["testada_em"]}"' in c.get(endereco).text


def test_banco_sem_a_data_do_teste_ganha_a_coluna_e_mantem_o_que_tinha(tmp_path):
    banco = Banco(tmp_path / "d.db")
    con = banco.conectar()
    con.execute("CREATE TABLE databricks_acesso (catalogo TEXT NOT NULL, esquema TEXT NOT NULL, tabela TEXT NOT NULL, "
                "situacao TEXT NOT NULL, PRIMARY KEY (catalogo, esquema, tabela))")
    con.execute("INSERT INTO databricks_acesso VALUES ('c', 'e', 't', 'vazia')")
    con.commit()
    con.close()
    a = AcessoDatabricks(banco)
    assert a.ler() == {("c", "e", "t"): "vazia"} and a.testes() == {}
    quando = a.gravar("c", "e", "t", "tem")
    assert a.ler() == {("c", "e", "t"): "tem"} and a.testes() == {("c", "e", "t"): quando}


def test_contagem_antiga_sai_quando_a_tabela_muda_de_vazia_para_com_dados(tmp_path):
    a = AcessoDatabricks(Banco(tmp_path / "d.db"))
    for tabela in ("t", "outra"):
        a.gravar("c", "e", tabela, "vazia")
        a.gravar_contagem("c", "e", tabela, 0)
    a.gravar("c", "e", "outra", "vazia")  # mesma situação: a contagem continua
    a.gravar("c", "e", "t", "tem")
    assert set(a.contagens()) == {("c", "e", "outra")}

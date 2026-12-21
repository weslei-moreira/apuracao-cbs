import re
from html import unescape

import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.importacao.esquemas import calcular_dv
from databricks.test_databricks import COLUNAS, LINHAS, RAIZ, conectar, falso, pedir, web  # noqa: F401 - fixtures

OUTRA = "87654321"


def matriz(c, cod, raiz, sigla):
    return c.post("/matrizes", data={"cod_entidade": cod, "raiz": raiz, "acronimo": sigla})


def cadastrar_duas(c):
    matriz(c, "10", RAIZ, "AAA")
    matriz(c, "20", OUTRA, "BBB")


# ---------------- Configuração ----------------
def test_cadastro_aparece_na_configuracao_e_aceita_raiz_formatada(web):  # noqa: F811
    c, *_ = web
    assert "Nenhuma matriz cadastrada" in c.get("/").text
    r = matriz(c, "9001", "12.345.678", "AAA")
    assert r.status_code == 200 and "Matriz salva." in r.text
    t = c.get("/").text
    assert "9001" in t and "12345678" in t and "AAA" in t and '<option value="12345678">AAA — 12345678</option>' in t


def test_erro_mantem_o_digitado_e_nao_grava(web):  # noqa: F811
    c, *_ = web
    r = matriz(c, "9001", "123", "Sigla Digitada")
    assert r.status_code == 422 and "exatamente 8 dígitos" in r.text and "Sigla Digitada" in r.text
    matriz(c, "1", RAIZ, "AAA")
    r = matriz(c, "2", RAIZ, "BBB")
    assert r.status_code == 422 and "já está cadastrada no código 1" in r.text


def test_remover_e_csrf(web):  # noqa: F811
    c, *_ = web
    matriz(c, "1", RAIZ, "AAA")
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert sem.post("/matrizes", data={"cod_entidade": "2", "raiz": OUTRA, "acronimo": "B"}).status_code == 403
    assert sem.post("/matrizes/remover", data={"cod_entidade": "1"}).status_code == 403
    assert "AAA" in c.get("/").text
    r = c.post("/matrizes/remover", data={"cod_entidade": "1"})
    assert "Matriz removida" in r.text and "Nenhuma matriz cadastrada" in r.text


# ---------------- importação pela matriz ----------------
def linhas_da_raiz(raiz):
    """O Databricks real filtra pela raiz; o falso precisa devolver CNPJs dela."""
    saida = []
    for i, (nome, tipo) in enumerate([("Matriz", "União"), ("Loja X", "Loja"), ("Escola Y", "Escola / Colégio")], 1):
        base = f"{raiz}{i:04d}"
        saida.append([base + calcular_dv(base), nome, tipo, "1", "1", "20"])
    return saida


def sql_de_entidades(falso):
    return next(s for s in reversed(falso.sqls) if "startswith" in s["statement"])


def test_importa_so_a_raiz_da_matriz_escolhida(web, falso):  # noqa: F811
    c, _, pasta = web
    conectar(c)
    cadastrar_duas(c)
    t = c.get("/importar/databricks?listar=1&catalogo=catalogo_a&tabela=esq.entidade").text
    assert "BBB — raiz 87654321 (cód. 20)" in t and "AAA — raiz 12345678 (cód. 10)" in t
    falso.regras.append(("startswith", linhas_da_raiz(OUTRA)))
    r = pedir(c, acao="importar", matriz="20", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/importar/databricks?matriz=20&novas=")
    assert sql_de_entidades(falso)["parameters"] == [{"name": "raiz", "value": OUTRA}]
    servico = ServicoImportacao(Banco(pasta / "dados.db"))
    assert servico.ler("estabelecimentos", RAIZ) == [] and len(servico.ler("estabelecimentos", OUTRA)) == 3
    t = c.get(r.headers["location"]).text
    assert "para BBB: 3 incluído(s)" in t and "escolha a raiz 87654321 no CNPJ base" in t


def test_matriz_da_raiz_configurada_vai_para_estabelecimentos(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    cadastrar_duas(c)
    r = pedir(c, acao="importar", matriz="10", follow_redirects=False)
    assert r.headers["location"].startswith("/estabelecimentos?novas=3")


def test_sem_escolher_matriz_nao_importa(web, falso):  # noqa: F811
    c, _, pasta = web
    conectar(c)
    cadastrar_duas(c)
    assert pedir(c, acao="conferir", matriz="").status_code == 422
    assert pedir(c, acao="importar", matriz="99", conferido="x").status_code == 422
    assert ServicoImportacao(Banco(pasta / "dados.db")).ler("estabelecimentos", RAIZ) == []


def test_trocar_de_matriz_depois_de_conferir_nao_grava(web, falso):  # noqa: F811
    c, _, pasta = web
    conectar(c)
    cadastrar_duas(c)
    conferencia = pedir(c, acao="conferir", matriz="10").text
    conferido = unescape(re.search(r'name="conferido" value="([^"]*)"', conferencia)[1])
    r = pedir(c, acao="importar", matriz="20", conferido=conferido)
    assert r.status_code == 409 and "mudou depois da conferência" in r.text
    assert ServicoImportacao(Banco(pasta / "dados.db")).ler("estabelecimentos", OUTRA) == []


# ---------------- tabela padrão ----------------
def test_tabela_guardada_abre_pronta_sem_consultar(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    pedir(c, acao="importar")
    antes = len(falso.pedidos)
    t = c.get("/importar/databricks").text
    assert len(falso.pedidos) == antes  # abrir a tela não liga o warehouse
    assert "Tabela padrão" in t and "catalogo_a.esq.entidade" in t and 'name="salvo" value="1"' in t
    assert 'name="col_cnpj" value="nrDocumento"' in t and "Mudar a tabela ou as colunas" in t
    r = c.post("/importar/databricks", data={"catalogo": "catalogo_a", "tabela": "esq.entidade", "salvo": "1", "acao": "conferir",
                                              "col_cnpj": "nrDocumento", "col_nome": "Nome"})
    assert r.status_code == 200 and "Nada foi gravado" in r.text and "Tabela padrão" in r.text
    assert not any("information_schema.columns" in p["statement"] for p in falso.sqls[-2:])  # não relê as colunas


def test_mudar_a_tabela_volta_ao_passo_a_passo(web):  # noqa: F811
    c, *_ = web
    conectar(c)
    pedir(c, acao="importar", col_codigo="Codigo")
    t = c.get("/importar/databricks?catalogo=catalogo_a&tabela=esq.entidade").text
    assert "Tabela padrão" not in t and '<option value="nrDocumento" selected>' in t and '<option value="Codigo" selected>' in t


# ---------------- conferência do código da matriz ----------------
@pytest.mark.parametrize("devolve,trecho", [
    ([], "não existe nessa tabela"),
    ([["99999999000100"]], "tem a raiz 99999999"),
    ([["12345678000195"]], None)])
def test_conferir_codigo_da_matriz(web, falso, devolve, trecho):  # noqa: F811
    c, *_ = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    falso.regras.append(("= :cod", devolve))
    r = pedir(c, acao="conferir", matriz="10", col_codigo="Codigo")
    assert r.status_code == 200 and "Nada foi gravado" in r.text
    assert (trecho in r.text) if trecho else ("Confira a matriz" not in r.text and "não existe" not in r.text)
    assert {"name": "cod", "value": "10"} in next(s for s in falso.sqls if "= :cod" in s["statement"])["parameters"]


def test_falha_na_conferencia_vira_aviso_e_nao_bloqueia(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    falso.regras.append(("= :cod", "COLUMN_NOT_FOUND"))
    r = pedir(c, acao="conferir", matriz="10", col_codigo="Codigo")
    assert r.status_code == 200 and "Não consegui conferir o código da matriz" in r.text and "novo(s)" in r.text


def test_codigo_decimal_e_comparado_sem_o_ponto_zero(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    pedir(c, acao="conferir", matriz="10", col_codigo="Codigo")
    assert "'[.]0+$'" in next(s for s in falso.sqls if "= :cod" in s["statement"])["statement"]


def test_salvar_matriz_existente_avisa_a_raiz_anterior(web):  # noqa: F811
    c, *_ = web
    matriz(c, "10", RAIZ, "AAA")
    assert "Matriz salva." in matriz(c, "10", RAIZ, "Novo nome").text
    r = matriz(c, "10", OUTRA, "AAA")
    assert f"A raiz anterior desse código era {RAIZ}" in r.text


def test_remover_matriz_que_nao_existe_diz_isso(web):  # noqa: F811
    c, *_ = web
    assert "já não estava na lista" in c.post("/matrizes/remover", data={"cod_entidade": "7"}).text


def test_raiz_trocada_depois_de_conferir_nao_grava(web, falso):  # noqa: F811
    c, _, pasta = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    conferencia = pedir(c, acao="conferir", matriz="10").text
    conferido = unescape(re.search(r'name="conferido" value="([^"]*)"', conferencia)[1])
    matriz(c, "10", OUTRA, "AAA")  # outra aba troca a raiz do mesmo código
    r = pedir(c, acao="importar", matriz="10", conferido=conferido)
    assert r.status_code == 409 and ServicoImportacao(Banco(pasta / "dados.db")).ler("estabelecimentos", RAIZ) == []


def test_matriz_removida_em_outra_aba_diz_qual(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    cadastrar_duas(c)
    c.post("/matrizes/remover", data={"cod_entidade": "20"})
    assert "A matriz 20 não está mais cadastrada" in pedir(c, acao="conferir", matriz="20").text


def test_tabela_guardada_sem_codigo_avisa_que_nao_confere(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    pedir(c, acao="importar", matriz="10")  # sem col_codigo
    assert "a matriz não será conferida" in c.get("/importar/databricks").text


def test_sem_coluna_de_codigo_nao_confere(web, falso):  # noqa: F811
    c, *_ = web
    conectar(c)
    matriz(c, "10", RAIZ, "AAA")
    pedir(c, acao="conferir", matriz="10")
    assert not any(":cod" in s["statement"] for s in falso.sqls)

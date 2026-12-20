import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from apuracao_cbs.config.cofre import CofreMemoria
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.esquemas import calcular_dv
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.web.app import criar_app

RAIZ = "12345678"
IGREJA = "123456780001" + calcular_dv("123456780001")
LOJA = "123456780002" + calcular_dv("123456780002")
BRASILIA = timezone(timedelta(hours=-3))


@pytest.fixture
def ctx(tmp_path):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None,
                    relogio=lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    c.headers["X-CSRF-Token"] = token
    c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": RAIZ, "client_id": "id-teste",
                                   "client_secret": "segredo-teste", "csrf_token": token})
    svc = ServicoImportacao(Banco(tmp_path / "dados.db"))
    svc.importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"], [
        {"cnpj": IGREJA, "nome": "Igreja <b>Matriz</b>", "tipo": "igreja", "vende": "N"},
        {"cnpj": LOJA, "nome": "Livraria", "tipo": "loja", "vende": "S"}], "e.csv", RAIZ)
    svc.importar("operacoes_saida", ["cnpj", "competencia", "natureza", "valor_bruto"], [
        {"cnpj": LOJA, "competencia": "2026-11", "natureza": "livro", "valor_bruto": "1000,00"},
        {"cnpj": LOJA, "competencia": "2026-11", "natureza": "tributada_exceto_livros", "valor_bruto": "500,00"},
        {"cnpj": IGREJA, "competencia": "2026-11", "natureza": "aluguel_imune", "valor_bruto": "200,00"}], "o.csv", RAIZ)
    svc.importar("compras_creditaveis", ["cnpj", "competencia", "categoria", "valor", "fornecedor_regime"], [
        {"cnpj": LOJA, "competencia": "2026-11", "categoria": "bem_servico_comum", "valor": "400,00", "fornecedor_regime": "normal"},
        {"cnpj": IGREJA, "competencia": "2026-11", "categoria": "bem_servico_comum", "valor": "200,00", "fornecedor_regime": "normal"}], "c.csv", RAIZ)
    return c, token


def form(token, **campos):
    base = {"csrf_token": token, "aliquota_pct": "10", "modo_preco": "repasse", "leitura_livros": "R1",
            "outras_operacoes": "imune", "excluir_icms": "sim", "fator_reduzida_pct": "50",
            "fracao_desconhecido_pct": "50", "fracao_simples_pct": "0", "fracao_mei_pct": "0",
            "base_compras_pct": "100", "criterio_rateio": "B", "periodo_inicio": "", "periodo_fim": ""}
    base.update(campos)
    return base


def test_sem_configuracao_orienta(tmp_path):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None)
    assert "configure" in TestClient(app, base_url="http://127.0.0.1:8765").get("/simulador").text.lower()


def test_pagina_inicial_usa_exemplo_e_avisa(ctx):
    c, _ = ctx
    t = c.get("/simulador").text
    assert "SIMULAÇÃO" in t and "valores de exemplo" in t.lower() and "8,8" in t
    for codigo in ("A —", "A2 —", "B —", "B2 —"):
        assert codigo in t


def test_salvar_parametros_e_ver_valores_em_reais(ctx):
    c, token = ctx
    r = c.post("/simulador/parametros", data=form(token), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/simulador?salvo=1"
    t = c.get("/simulador?salvo=1").text
    assert "Parâmetros salvos" in t and "valores de exemplo" not in t.lower()
    assert "50,00" in t and "R$" not in t         # débito do cenário A: 500 * 10%
    assert "Parâmetros salvos" not in c.get("/simulador").text


def test_parametro_invalido_mantem_o_digitado(ctx):
    c, token = ctx
    r = c.post("/simulador/parametros", data=form(token, aliquota_pct="0", periodo_inicio="11/2026"))
    assert r.status_code == 422 and "aliquota_cbs" in r.text
    assert 'value="11/2026"' in r.text


def test_percentual_com_virgula_e_texto_invalido(ctx):
    c, token = ctx
    assert c.post("/simulador/parametros", data=form(token, aliquota_pct="8,8")).status_code == 200
    assert c.post("/simulador/parametros", data=form(token, aliquota_pct="abc")).status_code == 422


def test_salvar_sem_csrf_retorna_403(ctx):
    c, token = ctx
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    sem_token = {k: v for k, v in form(token).items() if k != "csrf_token"}
    assert sem.post("/simulador/parametros", data=sem_token).status_code == 403


def test_relatorios_xlsx_e_csv(ctx):
    c, token = ctx
    c.post("/simulador/parametros", data=form(token))
    x = c.get("/simulador/relatorio.xlsx")
    assert x.status_code == 200 and "attachment" in x.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[0] == "Comparativo"
    csv = c.get("/simulador/relatorio.csv")
    assert csv.status_code == 200 and csv.content.decode("utf-8-sig").startswith("SIMULAÇÃO")
    assert c.get("/simulador/relatorio.pdf").status_code == 404


def test_nome_do_cadastro_e_escapado_no_rateio(ctx):
    c, token = ctx
    c.post("/simulador/parametros", data=form(token))
    t = c.get("/simulador").text
    assert "<b>Matriz</b>" not in t and "&lt;b&gt;Matriz&lt;/b&gt;" in t


def test_periodo_sem_dados_mostra_aviso(ctx):
    c, token = ctx
    c.post("/simulador/parametros", data=form(token, periodo_inicio="2030-01"))
    assert "sem dados para simular" in c.get("/simulador").text.lower()


def test_arquivo_de_parametros_ilegivel_mostra_aviso_e_nao_quebra(ctx, tmp_path):
    c, token = ctx
    (tmp_path / "simulador.json").write_text("[1, 2, 3]", encoding="utf-8")
    r = c.get("/simulador")
    assert r.status_code == 200 and "ilegível" in r.text and "valores de exemplo" in r.text.lower()


def test_tela_usa_o_rotulo_vendas_tributaveis(ctx):
    c, token = ctx
    assert "Vendas tributáveis" in c.get("/simulador").text and "Base tributável" not in c.get("/simulador").text

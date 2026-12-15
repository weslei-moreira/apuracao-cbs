import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.esquemas import calcular_dv
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.simulador.dados import carregar_entradas, carregar_parametros, ler_parametros, salvar_parametros
from apuracao_cbs.simulador.motor import simular
from apuracao_cbs.simulador.parametros import Parametros
from apuracao_cbs.simulador.relatorio import relatorio_csv, relatorio_xlsx

RAIZ = "12345678"
IGREJA = "123456780001" + calcular_dv("123456780001")
LOJA = "123456780002" + calcular_dv("123456780002")


@pytest.fixture
def banco(tmp_path):
    b = Banco(tmp_path / "dados.db")
    svc = ServicoImportacao(b)
    svc.importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"], [
        {"cnpj": IGREJA, "nome": "Igreja", "tipo": "igreja", "vende": "N"},
        {"cnpj": LOJA, "nome": "Livraria", "tipo": "loja", "vende": "S"}], "e.csv", RAIZ)
    svc.importar("operacoes_saida", ["cnpj", "competencia", "natureza", "valor_bruto", "desconto", "icms"], [
        {"cnpj": LOJA, "competencia": "2026-11", "natureza": "livro", "valor_bruto": "1000,00", "desconto": "", "icms": ""},
        {"cnpj": LOJA, "competencia": "2026-11", "natureza": "tributada_exceto_livros", "valor_bruto": "500,00", "desconto": "50,00", "icms": "60,00"},
        {"cnpj": IGREJA, "competencia": "2026-11", "natureza": "aluguel_imune", "valor_bruto": "200,00", "desconto": "", "icms": ""}], "o.csv", RAIZ)
    svc.importar("compras_creditaveis", ["cnpj", "competencia", "categoria", "valor", "fornecedor_regime"], [
        {"cnpj": LOJA, "competencia": "2026-11", "categoria": "bem_servico_comum", "valor": "400,00", "fornecedor_regime": "normal"}], "c.csv", RAIZ)
    return b


def test_carregar_entradas_do_banco(banco):
    e = carregar_entradas(banco, RAIZ)
    assert e.lojas == frozenset({LOJA}) and e.nomes[IGREJA] == "Igreja"
    assert {(o.cnpj, o.natureza, o.valor_bruto, o.desconto, o.icms) for o in e.operacoes} >= {
        (LOJA, "tributada_exceto_livros", 50000, 5000, 6000), (IGREJA, "aluguel_imune", 20000, 0, 0)}
    assert e.compras[0].valor == 40000 and e.compras[0].fornecedor_regime == "normal"
    assert carregar_entradas(banco, "87654321").operacoes == ()


def test_simulacao_de_ponta_a_ponta_com_dados_importados(banco):
    sim = simular(carregar_entradas(banco, RAIZ), Parametros(aliquota_cbs=Decimal("0.10")))
    assert sim.cenarios["A"].meses[0].debito == 3900  # (500-50-60) * 10%


def test_parametros_guardados_em_arquivo_e_exemplo_na_falta(tmp_path):
    assert carregar_parametros(tmp_path).eh_exemplo
    salvar_parametros(tmp_path, Parametros(aliquota_cbs=Decimal("0.09"), criterio_rateio="A"))
    lidos = carregar_parametros(tmp_path)
    assert lidos.aliquota_cbs == Decimal("0.09") and lidos.criterio_rateio == "A" and not lidos.eh_exemplo
    (tmp_path / "simulador.json").write_text("{ não é json", encoding="utf-8")
    assert carregar_parametros(tmp_path).eh_exemplo  # arquivo corrompido: volta ao exemplo, sem quebrar


def sim_pronta(banco):
    return simular(carregar_entradas(banco, RAIZ), Parametros(aliquota_cbs=Decimal("0.10")))


def test_relatorio_xlsx(banco):
    wb = load_workbook(io.BytesIO(relatorio_xlsx(sim_pronta(banco))))
    assert wb.sheetnames == ["Comparativo", "Mensal", "Rateio", "Parâmetros"]
    comp = [[c.value for c in linha] for linha in wb["Comparativo"].iter_rows()]
    assert "SIMULAÇÃO" in str(comp[0][0]).upper()
    cabecalho = next(l for l in comp if l and l[0] == "Cenário")
    assert cabecalho[1:] == ["Débito", "Créditos brutos", "Anulação", "Créditos líquidos", "A pagar", "Saldo credor final"]
    linha_a = next(l for l in comp if l and str(l[0]).startswith("A —"))
    assert linha_a[1] == pytest.approx(39.00)
    params = {l[0].value: l[1].value for l in wb["Parâmetros"].iter_rows() if l[0].value}
    assert params["aliquota_cbs"] == "0.10"


def test_relatorio_csv_em_formato_brasileiro(banco):
    texto = relatorio_csv(sim_pronta(banco)).decode("utf-8-sig")
    linhas = texto.splitlines()
    assert linhas[0].startswith("SIMULAÇÃO") and "Cenário;Débito;" in texto
    assert any(l.startswith("A —") and ";39,00;" in l for l in linhas)


def test_loja_inativa_nao_conta_como_loja(banco):
    ServicoImportacao(banco).importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende", "ativo"], [
        {"cnpj": LOJA, "nome": "Livraria", "tipo": "loja", "vende": "S", "ativo": "N"}], "e2.csv", RAIZ)
    e = carregar_entradas(banco, RAIZ)
    assert LOJA not in e.lojas and LOJA in e.inativos


def test_parametros_json_que_nao_e_objeto_ou_corrompido_volta_ao_exemplo_com_aviso(tmp_path):
    assert ler_parametros(tmp_path)[1] is None          # arquivo ausente: sem aviso
    for conteudo in ("[1, 2]", '"texto"', "{ quebrado", '{"aliquota_cbs": "abc"}', '{"excluir_icms_da_base": "false", "aliquota_cbs": "0.1"}'):
        (tmp_path / "simulador.json").write_text(conteudo, encoding="utf-8")
        parametros, aviso = ler_parametros(tmp_path)
        assert parametros.eh_exemplo and aviso and "ilegível" in aviso
        assert carregar_parametros(tmp_path).eh_exemplo


def sim_com_nome(banco, nome, exemplo=False):
    ServicoImportacao(banco).importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"], [
        {"cnpj": IGREJA, "nome": nome, "tipo": "igreja", "vende": "N"}, {"cnpj": LOJA, "nome": "L", "tipo": "loja", "vende": "S"}], "e3.csv", RAIZ)
    params = Parametros(aliquota_cbs=Decimal("0.10"), eh_exemplo=exemplo)
    return simular(carregar_entradas(banco, RAIZ), params)


def test_xlsx_nao_executa_formula_vinda_do_cadastro(banco):
    sim = sim_com_nome(banco, '=HYPERLINK("http://mal.example","clique")')
    wb = load_workbook(io.BytesIO(relatorio_xlsx(sim)))
    for aba in wb:
        for linha in aba.iter_rows():
            for celula in linha:
                assert celula.data_type != "f", (aba.title, celula.coordinate)
    nomes = [c.value for l in wb["Rateio"].iter_rows() for c in l if isinstance(c.value, str) and "HYPERLINK" in c.value]
    assert nomes  # o texto está lá, só não é fórmula


def test_csv_neutraliza_formula(banco):
    texto = relatorio_csv(sim_com_nome(banco, "=1+1")).decode("utf-8-sig")
    assert ";=1+1;" not in texto and "'=1+1" in texto


def test_relatorios_marcam_parametros_de_exemplo(banco):
    sim = sim_com_nome(banco, "Igreja", exemplo=True)
    primeira = load_workbook(io.BytesIO(relatorio_xlsx(sim)))["Comparativo"]["A1"].value
    assert "EXEMPLO" in primeira.upper() and "NÃO USAR PARA DECIDIR" in primeira.upper()
    assert relatorio_csv(sim).decode("utf-8-sig").splitlines()[0].upper().startswith("PARÂMETROS DE EXEMPLO")
    assert "EXEMPLO" not in relatorio_csv(sim_com_nome(banco, "Igreja", exemplo=False)).decode("utf-8-sig").splitlines()[0].upper()


def test_csv_traz_parametros_avisos_e_rateio(banco):
    texto = relatorio_csv(sim_com_nome(banco, "Igreja")).decode("utf-8-sig")
    assert "aliquota_cbs;0.10" in texto and "Rateio" in texto and "Parâmetros" in texto

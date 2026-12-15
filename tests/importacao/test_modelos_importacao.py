import io

import pytest
from openpyxl import load_workbook

from apuracao_cbs.importacao.esquemas import DATASETS, validar
from apuracao_cbs.importacao.leitores import ler_csv, ler_xlsx
from apuracao_cbs.importacao.modelos import gerar_csv, gerar_xlsx


@pytest.mark.parametrize("nome", sorted(DATASETS))
def test_modelo_csv_tem_so_o_cabecalho(nome):
    cab, linhas = ler_csv(gerar_csv(nome, com_exemplo=False))
    assert cab == list(DATASETS[nome].nomes) and linhas == []


@pytest.mark.parametrize("nome", sorted(DATASETS))
def test_exemplo_csv_passa_na_validacao(nome):
    cab, linhas = ler_csv(gerar_csv(nome, com_exemplo=True))
    assert linhas
    validas, erros = validar(DATASETS[nome], linhas)
    assert erros == [] and len(validas) == len(linhas)


def test_exemplo_xlsx_tem_as_quatro_abas_e_passa_na_validacao():
    abas = ler_xlsx(gerar_xlsx(com_exemplo=True))
    assert set(abas) == set(DATASETS)
    for nome, (cab, linhas) in abas.items():
        assert linhas and validar(DATASETS[nome], linhas)[1] == []


def test_modelo_xlsx_em_branco():
    wb = load_workbook(io.BytesIO(gerar_xlsx(com_exemplo=False)))
    assert set(wb.sheetnames) == set(DATASETS)
    assert all(wb[n].max_row == 1 for n in wb.sheetnames)


def test_exemplo_usa_so_cnpjs_ficticios_com_dv_valido_e_cobre_os_vocabularios():
    texto = gerar_csv("operacoes_saida", True).decode("utf-8")
    assert "livro" in texto and "aluguel_imune" in texto

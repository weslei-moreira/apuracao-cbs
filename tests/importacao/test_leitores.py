import io
from datetime import datetime

import pytest
from openpyxl import Workbook

from apuracao_cbs.importacao.leitores import MAX_LINHAS, ErroLeitura, ler_csv, ler_xlsx


def test_csv_ponto_e_virgula_com_bom_e_crlf():
    dados = "﻿cnpj;nome;valor\r\n12345678000195;Loja \"Um\";1.500,75\r\n\r\n;;\r\n12345678000276;Outra;2,00\r\n".encode("utf-8")
    cabecalho, linhas = ler_csv(dados)
    assert cabecalho == ["cnpj", "nome", "valor"]
    assert linhas == [
        {"cnpj": "12345678000195", "nome": 'Loja "Um"', "valor": "1.500,75"},
        {"cnpj": "12345678000276", "nome": "Outra", "valor": "2,00"},
    ]


def test_csv_em_ansi_do_excel_e_acentos():
    dados = "nome;tipo\nAssociação Paranaense;igreja\n".encode("cp1252")
    _, linhas = ler_csv(dados)
    assert linhas[0]["nome"] == "Associação Paranaense"


def test_csv_separado_por_virgula_e_tab():
    assert ler_csv(b"a,b\n1,2\n")[1] == [{"a": "1", "b": "2"}]
    assert ler_csv(b"a\tb\n1\t2\n")[1] == [{"a": "1", "b": "2"}]


def test_csv_marca_o_excesso_de_celulas_em_vez_de_descartar():
    _, linhas = ler_csv(b"a;b\n1;2;3;4\n")
    assert linhas == [{"a": "1", "b": "2", "__excesso__": 2}]
    _, ok = ler_csv(b"a;b\n1;2;;\n")  # células extras vazias não contam
    assert ok == [{"a": "1", "b": "2"}]


def test_csv_vazio_levanta_erro():
    with pytest.raises(ErroLeitura, match="vazio"):
        ler_csv(b"")
    with pytest.raises(ErroLeitura, match="vazio"):
        ler_csv(b"\n\n")


def test_csv_com_linhas_demais_e_recusado():
    corpo = "a\n" + "1\n" * (MAX_LINHAS + 1)
    with pytest.raises(ErroLeitura, match="linhas"):
        ler_csv(corpo.encode())


def _xlsx(abas):
    wb = Workbook()
    wb.remove(wb.active)
    for nome, linhas in abas.items():
        ws = wb.create_sheet(nome)
        for linha in linhas:
            ws.append(linha)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_abas_e_tipos_de_celula():
    dados = _xlsx({
        "Operacoes_Saida": [["cnpj", "competencia", "valor_bruto"], [12345678000195, datetime(2026, 11, 1), 1500.75],
                            [None, None, None], ["04252011000110", "2026-12", 10.0]],
        "estabelecimentos": [["cnpj", "nome"], ["12345678000195", "Loja"]],
        "Planilha extra": [["x"], ["y"]],
    })
    abas = ler_xlsx(dados)
    assert set(abas) == {"operacoes_saida", "estabelecimentos"}
    cab, linhas = abas["operacoes_saida"]
    assert cab == ["cnpj", "competencia", "valor_bruto"]
    assert linhas == [
        {"cnpj": "12345678000195", "competencia": "2026-11", "valor_bruto": "1500.75"},
        {"cnpj": "04252011000110", "competencia": "2026-12", "valor_bruto": "10"},
    ]


def test_xlsx_formula_com_precisao_do_excel_vira_valor_limpo():
    dados = _xlsx({"lancamentos_cbs": [["competencia", "tipo", "valor"], ["2026-11", "pagamento", 0.1 + 0.2]]})
    assert ler_xlsx(dados)["lancamentos_cbs"][1][0]["valor"] == "0.3"


def test_xlsx_excesso_de_celulas_e_marcado():
    dados = _xlsx({"lancamentos_cbs": [["competencia", "tipo", "valor"], ["2026-11", "pagamento", 1, "sobra"]]})
    assert ler_xlsx(dados)["lancamentos_cbs"][1][0]["__excesso__"] == 1


def test_xlsx_com_abas_de_mesmo_nome_normalizado_e_erro():
    dados = _xlsx({"operacoes_saida": [["cnpj"], ["1"]], "Operacoes Saida": [["cnpj"], ["2"]]})
    with pytest.raises(ErroLeitura, match="repetid"):
        ler_xlsx(dados)


def test_xlsx_com_razao_de_compressao_absurda_e_recusado():
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("xl/sharedStrings.xml", b"a" * (60 * 1024 * 1024))  # 60 MB que comprimem para ~60 KB
    with pytest.raises(ErroLeitura, match="muito grande"):
        ler_xlsx(buf.getvalue())


def test_xlsx_com_xml_quebrado_vira_erro_amigavel():
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types><Default Extension='xml' ContentType='x'/>")
        z.writestr("xl/workbook.xml", "<workbook><sheets>")
    with pytest.raises(ErroLeitura):
        ler_xlsx(buf.getvalue())


def test_xlsx_com_milhoes_de_linhas_vazias_tem_teto(monkeypatch):
    from apuracao_cbs.importacao import leitores

    monkeypatch.setattr(leitores, "MAX_LINHAS", 5)
    dados = _xlsx({"lancamentos_cbs": [["competencia", "tipo", "valor"]] + [[None, None, None]] * 50})
    with pytest.raises(ErroLeitura, match="linhas"):
        ler_xlsx(dados)


def test_xlsx_invalido_levanta_erro_amigavel():
    with pytest.raises(ErroLeitura, match="planilha"):
        ler_xlsx(b"isto nao e um xlsx")


def test_xlsx_sem_nenhuma_aba_conhecida():
    with pytest.raises(ErroLeitura, match="abas"):
        ler_xlsx(_xlsx({"Outra": [["a"], ["1"]]}))

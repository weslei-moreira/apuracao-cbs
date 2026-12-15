"""Relatórios da simulação (xlsx e CSV). Todo relatório sai marcado como SIMULAÇÃO."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font

from apuracao_cbs.simulador.motor import CENARIOS, Simulacao

AVISO = "SIMULAÇÃO — não é a apuração oficial da CBS. Parâmetros e teses definidos pelo usuário."
AVISO_EXEMPLO = "PARÂMETROS DE EXEMPLO — NÃO USAR PARA DECIDIR. Troque pelos valores definidos com o jurídico e salve."
PERIGOSOS = ("=", "+", "-", "@", "\t", "\r")
CABECALHO = ["Cenário", "Débito", "Créditos brutos", "Anulação", "Créditos líquidos", "A pagar", "Saldo credor final"]
MENSAL = ["Cenário", "Competência", "Vendas tributáveis", "Débito", "Créditos brutos", "Razão da anulação", "Anulação",
          "Créditos líquidos", "Saldo inicial", "Usado do saldo e dos créditos", "A pagar", "Saldo final"]


def _reais(centavos: int) -> Decimal:
    return Decimal(centavos) / 100


def _linha_totais(c):
    t = c.totais
    return [c.rotulo, *(_reais(v) for v in (t.debito, t.creditos, t.anulacao, t.creditos_liquidos, t.a_pagar, t.saldo_credor_final))]


def _linhas_mensais(sim: Simulacao):
    for c in sim.cenarios.values():
        for m in c.meses:
            yield [c.rotulo, m.competencia, _reais(m.base_tributavel), _reais(m.debito), _reais(m.creditos),
                   m.razao.quantize(Decimal("0.0001")), _reais(m.anulacao), _reais(m.creditos_liquidos),
                   _reais(m.saldo_inicial), _reais(m.usado), _reais(m.a_pagar), _reais(m.saldo_final)]


def _como_texto(livro: Workbook) -> None:
    """Texto vindo do cadastro nunca é fórmula: força célula de texto onde o openpyxl inferiria 'f'."""
    for aba in livro:
        for linha in aba.iter_rows():
            for celula in linha:
                if celula.data_type == "f":
                    celula.data_type = "s"


def _marca(sim: Simulacao) -> str:
    return f"{AVISO_EXEMPLO} {AVISO}" if sim.parametros.eh_exemplo else AVISO


def relatorio_xlsx(sim: Simulacao) -> bytes:
    livro = Workbook()
    aba = livro.active
    aba.title = "Comparativo"
    aba.append([_marca(sim)])
    aba["A1"].font = Font(bold=True, color="AA0000")
    aba.append([])
    aba.append(CABECALHO)
    for celula in aba[3]:
        celula.font = Font(bold=True)
    for c in sim.cenarios.values():
        aba.append([float(v) if isinstance(v, Decimal) else v for v in _linha_totais(c)])
    for a in sim.avisos:
        aba.append([])
        aba.append([f"Aviso: {a}"])
    aba.column_dimensions["A"].width = 56
    for coluna in "BCDEFG":
        aba.column_dimensions[coluna].width = 20
    for linha in aba.iter_rows(min_row=4, max_row=3 + len(sim.cenarios), min_col=2):
        for celula in linha:
            celula.number_format = '#,##0.00'

    mensal = livro.create_sheet("Mensal")
    mensal.append(MENSAL)
    for linha in _linhas_mensais(sim):
        mensal.append([float(v) if isinstance(v, Decimal) else v for v in linha])

    rateio = livro.create_sheet("Rateio")
    rateio.append(["Cenário", "Competência", "CNPJ", "Nome", "Anulação rateada", "Critério usado"])
    for c in sim.cenarios.values():
        for r in c.rateio:
            rateio.append([c.rotulo, r.competencia, r.cnpj, r.nome or "", float(_reais(r.anulacao)), r.criterio])

    parametros = livro.create_sheet("Parâmetros")
    for chave, valor in sim.parametros.para_dict().items():
        parametros.append([chave, valor])
    _como_texto(livro)
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


def _br(valor) -> str:
    return str(valor).replace(".", ",") if isinstance(valor, Decimal) else str(valor)


def _seguro(valor) -> str:
    """CSV: texto que o Excel leria como fórmula recebe um apóstrofo na frente."""
    texto = str(valor)
    return "'" + texto if isinstance(valor, str) and texto.startswith(PERIGOSOS) else texto


def relatorio_csv(sim: Simulacao) -> bytes:
    """CSV com ';' e vírgula decimal (abre direto no Excel em português)."""
    saida = io.StringIO()
    w = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    cent = lambda v: _br(v.quantize(Decimal("0.01"))) if isinstance(v, Decimal) else _seguro(v)  # noqa: E731
    if sim.parametros.eh_exemplo:
        w.writerow([AVISO_EXEMPLO])
    w.writerow([AVISO])
    w.writerow([])
    w.writerow(CABECALHO)
    for c in sim.cenarios.values():
        w.writerow([cent(v) for v in _linha_totais(c)])
    w.writerow([])
    w.writerow(MENSAL)
    for linha in _linhas_mensais(sim):
        w.writerow([_br(v) if isinstance(v, Decimal) and v.as_tuple().exponent < -2 else cent(v) for v in linha])
    w.writerow([])
    w.writerow(["Rateio"])
    w.writerow(["Cenário", "Competência", "CNPJ", "Nome", "Anulação rateada", "Critério usado"])
    for c in sim.cenarios.values():
        for r in c.rateio:
            w.writerow([c.rotulo, r.competencia, r.cnpj, _seguro(r.nome or ""), _br(_reais(r.anulacao)), r.criterio])
    w.writerow([])
    w.writerow(["Avisos"])
    for a in sim.avisos:
        w.writerow([_seguro(a)])
    w.writerow([])
    w.writerow(["Parâmetros"])
    for chave, valor in sim.parametros.para_dict().items():
        w.writerow([chave, _seguro(valor)])
    return ("\ufeff" + saida.getvalue()).encode("utf-8")

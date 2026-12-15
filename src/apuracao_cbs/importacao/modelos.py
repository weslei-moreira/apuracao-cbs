"""Modelos em branco e exemplos fictícios dos arquivos de importação (CSV e xlsx)."""

from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

from openpyxl import Workbook

from apuracao_cbs.importacao.esquemas import DATASETS, cnpj_valido


def _cnpj(base: str, filial: int) -> str:
    """CNPJ fictício com dígitos verificadores válidos (o importador confere o DV)."""
    parcial = f"{base}{filial:04d}"
    return next(f"{parcial}{dd:02d}" for dd in range(100) if cnpj_valido(f"{parcial}{dd:02d}"))


MATRIZ, LOJA, ESCOLA = _cnpj("12345678", 1), _cnpj("12345678", 2), _cnpj("12345678", 3)
FORNECEDOR = _cnpj("87654321", 1)


def _exemplos() -> dict[str, list[dict[str, str]]]:
    ops = []
    for mes, fator in (("2026-10", 1), ("2026-11", 2)):
        ops += [
            {"cnpj": LOJA, "competencia": mes, "natureza": "livro", "valor_bruto": f"{1000 * fator},00", "desconto": "10,00", "icms": ""},
            {"cnpj": LOJA, "competencia": mes, "natureza": "tributada_exceto_livros", "valor_bruto": f"{250 * fator},50", "desconto": "", "icms": "30,00"},
            {"cnpj": MATRIZ, "competencia": mes, "natureza": "aluguel_imune", "valor_bruto": "300,00", "desconto": "", "icms": ""},
        ]
    return {
        "estabelecimentos": [
            {"cnpj": MATRIZ, "nome": "Igreja Matriz (exemplo)", "tipo": "igreja", "vende": "N", "enquadramento_imunidade": "religiosa", "ativo": "S"},
            {"cnpj": LOJA, "nome": "Livraria Exemplo", "tipo": "loja", "vende": "S", "enquadramento_imunidade": "nenhum", "ativo": "S"},
            {"cnpj": ESCOLA, "nome": "Escola Exemplo", "tipo": "escola", "vende": "N", "enquadramento_imunidade": "educacao", "ativo": "S"},
        ],
        "operacoes_saida": ops,
        "compras_creditaveis": [
            {"cnpj": LOJA, "competencia": "2026-11", "categoria": "bem_servico_comum", "valor": "400,00", "fornecedor_cnpj": FORNECEDOR, "fornecedor_regime": "normal"},
            {"cnpj": LOJA, "competencia": "2026-11", "categoria": "imovel_aliquota_reduzida", "valor": "100,00", "fornecedor_cnpj": "", "fornecedor_regime": "simples"},
            {"cnpj": LOJA, "competencia": "2026-11", "categoria": "livro", "valor": "600,00", "fornecedor_cnpj": "", "fornecedor_regime": ""},
            {"cnpj": MATRIZ, "competencia": "2026-11", "categoria": "sem_credito", "valor": "50,00", "fornecedor_cnpj": "", "fornecedor_regime": "desconhecido"},
        ],
        "lancamentos_cbs": [
            {"competencia": "2026-11", "tipo": "debito", "valor": "10,00", "cnpj": LOJA, "conta": "2.1.01.001", "documento": "apuração 11/2026"},
            {"competencia": "2026-11", "tipo": "credito", "valor": "5,00", "cnpj": "", "conta": "1.1.04.002", "documento": ""},
            {"competencia": "2026-11", "tipo": "pagamento", "valor": "5,00", "cnpj": "", "conta": "", "documento": "DARF exemplo"},
        ],
    }


def gerar_csv(nome: str, com_exemplo: bool) -> bytes:
    """CSV com ';' e UTF-8 com BOM (abre direto no Excel em português)."""
    dataset = DATASETS[nome]
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    escritor.writerow(dataset.nomes)
    if com_exemplo:
        for linha in _exemplos()[nome]:
            escritor.writerow([linha.get(c, "") for c in dataset.nomes])
    return ("﻿" + saida.getvalue()).encode("utf-8")


def gerar_xlsx(com_exemplo: bool) -> bytes:
    livro = Workbook()
    livro.remove(livro.active)
    exemplos = _exemplos()
    for nome, dataset in DATASETS.items():
        aba = livro.create_sheet(nome)
        aba.append(list(dataset.nomes))
        for i, coluna in enumerate(dataset.nomes, start=1):
            aba.column_dimensions[aba.cell(1, i).column_letter].width = max(14, len(coluna) + 4)
        if com_exemplo:
            for linha in exemplos[nome]:
                aba.append([linha.get(c, "") for c in dataset.nomes])
        for coluna in ("A", "B", "C", "D", "E", "F"):  # CNPJ, competência e valores como texto
            for celula in aba[coluna][1:]:
                celula.number_format = "@"
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


def escrever_pasta(pasta: Path) -> list[Path]:
    pasta.mkdir(parents=True, exist_ok=True)
    escritos = []
    for nome in DATASETS:
        for prefixo, exemplo in (("modelo", False), ("exemplo", True)):
            destino = pasta / f"{prefixo}_{nome}.csv"
            destino.write_bytes(gerar_csv(nome, exemplo))
            escritos.append(destino)
    for prefixo, exemplo in (("modelo", False), ("exemplo", True)):
        destino = pasta / f"{prefixo}_contabilidade.xlsx"
        destino.write_bytes(gerar_xlsx(exemplo))
        escritos.append(destino)
    return escritos


if __name__ == "__main__":
    alvo = Path(sys.argv[1] if len(sys.argv) > 1 else "modelos-importacao")
    for caminho in escrever_pasta(alvo):
        print(caminho)

"""Leitura de CSV e xlsx: devolve texto cru por linha; a validação fica em esquemas.py."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date, datetime

from openpyxl import load_workbook

from apuracao_cbs.importacao.esquemas import DATASETS, normalizar_nome_coluna

MAX_LINHAS = 50_000


class ErroLeitura(Exception):
    """Arquivo ilegível ou fora do formato esperado (mensagem em português, sem dados do arquivo)."""


def _decodificar(dados: bytes) -> str:
    try:
        return dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        return dados.decode("cp1252", errors="replace")  # CSV salvo como "ANSI" pelo Excel


def ler_csv(dados: bytes) -> tuple[list[str], list[dict[str, str]]]:
    texto = _decodificar(dados)
    primeira = next((l for l in texto.splitlines() if l.strip()), "")
    if not primeira.strip(";,\t "):
        raise ErroLeitura("O arquivo está vazio.")
    delimitador = max((";", ",", "\t"), key=primeira.count)
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=delimitador)
    cabecalho: list[str] | None = None
    linhas: list[dict[str, str]] = []
    try:
        for celulas in leitor:
            if not any(c.strip() for c in celulas):
                continue
            if cabecalho is None:
                cabecalho = [c.strip() for c in celulas]
                continue
            if len(linhas) >= MAX_LINHAS:
                raise ErroLeitura(f"O arquivo tem mais de {MAX_LINHAS} linhas; divida-o por período.")
            linhas.append({c: v for c, v in zip(cabecalho, celulas)})
    except csv.Error:
        raise ErroLeitura("O arquivo CSV está mal formado.") from None
    if cabecalho is None:
        raise ErroLeitura("O arquivo está vazio.")
    return cabecalho, linhas


def _celula(valor: object) -> str:
    if valor is None:
        return ""
    if isinstance(valor, datetime) or isinstance(valor, date):
        return valor.strftime("%Y-%m")  # competência digitada como data
    if isinstance(valor, bool):
        return "S" if valor else "N"
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        return str(int(valor)) if valor.is_integer() else repr(valor)
    return str(valor)


def ler_xlsx(dados: bytes) -> dict[str, tuple[list[str], list[dict[str, str]]]]:
    """Uma aba por tabela (nome da aba = nome da tabela). Abas desconhecidas são ignoradas."""
    try:
        livro = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise ErroLeitura("Não foi possível abrir a planilha. Salve como .xlsx ou use CSV.") from None
    resultado: dict[str, tuple[list[str], list[dict[str, str]]]] = {}
    try:
        for aba in livro.worksheets:
            nome = normalizar_nome_coluna(aba.title)
            if nome not in DATASETS:
                continue
            cabecalho: list[str] | None = None
            linhas: list[dict[str, str]] = []
            for celulas in aba.iter_rows(values_only=True):
                textos = [_celula(c) for c in celulas]
                if not any(t.strip() for t in textos):
                    continue
                if cabecalho is None:
                    cabecalho = [t.strip() for t in textos]
                    continue
                if len(linhas) >= MAX_LINHAS:
                    raise ErroLeitura(f"A aba {aba.title} tem mais de {MAX_LINHAS} linhas; divida-a por período.")
                linhas.append({c: v for c, v in zip(cabecalho, textos) if c})
            if cabecalho is not None:
                resultado[nome] = ([c for c in cabecalho if c], linhas)
    finally:
        livro.close()
    if not resultado:
        raise ErroLeitura("A planilha não tem nenhuma das abas esperadas: " + ", ".join(DATASETS) + ".")
    return resultado

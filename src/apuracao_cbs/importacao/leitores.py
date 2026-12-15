"""Leitura de CSV e xlsx: devolve texto cru por linha; a validação fica em esquemas.py."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date, datetime

from openpyxl import load_workbook

from apuracao_cbs.importacao.esquemas import DATASETS, normalizar_nome_coluna

MAX_LINHAS = 50_000
MAX_DESCOMPRIMIDO = 200 * 1024 * 1024  # xlsx que descomprime além disto é recusado
MAX_RAZAO = 100  # razão de compressão suspeita (zip bomb) em arquivos internos grandes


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
            linha = {c: v for c, v in zip(cabecalho, celulas)}
            excesso = sum(1 for c in celulas[len(cabecalho):] if c.strip())
            if excesso:
                linha["__excesso__"] = excesso
            linhas.append(linha)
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
        return format(valor, ".15g")  # a precisão que o Excel mostra (0,1+0,2 = 0,3)
    return str(valor)


def _verificar_zip(dados: bytes) -> None:
    """Recusa planilhas que se expandem de forma absurda ao serem lidas (zip bomb)."""
    try:
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            infos = z.infolist()
    except zipfile.BadZipFile:
        raise ErroLeitura("Não foi possível abrir a planilha. Salve como .xlsx ou use CSV.") from None
    total = sum(i.file_size for i in infos)
    suspeito = any(i.file_size > 10 * 1024 * 1024 and i.file_size / max(i.compress_size, 1) > MAX_RAZAO for i in infos)
    if total > MAX_DESCOMPRIMIDO or suspeito:
        raise ErroLeitura("A planilha é muito grande depois de aberta. Divida-a por período ou use CSV.")


def ler_xlsx(dados: bytes) -> dict[str, tuple[list[str], list[dict[str, str]]]]:
    """Uma aba por tabela (nome da aba = nome da tabela). Abas desconhecidas são ignoradas."""
    _verificar_zip(dados)
    try:
        livro = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
    except Exception:
        raise ErroLeitura("Não foi possível abrir a planilha. Salve como .xlsx ou use CSV.") from None
    resultado: dict[str, tuple[list[str], list[dict[str, str]]]] = {}
    try:
        for aba in livro.worksheets:
            nome = normalizar_nome_coluna(aba.title)
            if nome not in DATASETS:
                continue
            if nome in resultado:
                raise ErroLeitura(f"A planilha tem abas repetidas para a tabela {nome}.")
            cabecalho: list[str] | None = None
            linhas: list[dict[str, str]] = []
            percorridas = 0
            for celulas in aba.iter_rows(values_only=True):
                percorridas += 1
                if percorridas > MAX_LINHAS + 1:
                    raise ErroLeitura(f"A aba {aba.title} tem mais de {MAX_LINHAS} linhas; divida-a por período.")
                textos = [_celula(c) for c in celulas]
                if not any(t.strip() for t in textos):
                    continue
                if cabecalho is None:
                    cabecalho = [t.strip() for t in textos]
                    continue
                if len(linhas) >= MAX_LINHAS:
                    raise ErroLeitura(f"A aba {aba.title} tem mais de {MAX_LINHAS} linhas; divida-a por período.")
                linha = {c: v for c, v in zip(cabecalho, textos) if c}
                excesso = sum(1 for i, t in enumerate(textos) if t.strip() and (i >= len(cabecalho) or not cabecalho[i]))
                if excesso:
                    linha["__excesso__"] = excesso
                linhas.append(linha)
            if cabecalho is not None:
                resultado[nome] = ([c for c in cabecalho if c], linhas)
    except ErroLeitura:
        raise
    except Exception:
        raise ErroLeitura("Não foi possível ler a planilha. Confira se o arquivo não está corrompido.") from None
    finally:
        livro.close()
    if not resultado:
        raise ErroLeitura("A planilha não tem nenhuma das abas esperadas: " + ", ".join(DATASETS) + ".")
    return resultado

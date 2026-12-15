"""Esquemas, vocabulário e validação dos quatro arquivos de importação da contabilidade."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_TEXTO = 200
COMPETENCIA_AAAA_MM = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")
COMPETENCIA_MM_AAAA = re.compile(r"(0[1-9]|1[0-2])/([0-9]{4})")
ANO_MIN, ANO_MAX = 2020, 2100
MAX_CENTAVOS = 10**16  # teto de sanidade: 100 trilhões de reais


@dataclass(frozen=True)
class ErroImportacao:
    linha: int  # número da linha no arquivo (cabeçalho = 1)
    coluna: str | None
    mensagem: str


def cnpj_valido(texto: str) -> bool:
    digitos = re.sub(r"[^0-9]", "", texto)
    if len(digitos) != 14 or len(set(digitos)) == 1:
        return False

    def dv(base: str) -> int:
        pesos = list(range(len(base) - 7, 1, -1)) + list(range(9, 1, -1))
        soma = sum(int(d) * p for d, p in zip(base, pesos))
        resto = soma % 11
        return 0 if resto < 2 else 11 - resto

    d1 = dv(digitos[:12])
    d2 = dv(digitos[:12] + str(d1))
    return digitos[12:] == f"{d1}{d2}"


# ---- conversores: texto -> valor normalizado, ou ValueError em português --------------
def _cnpj(texto: str) -> str:
    digitos = re.sub(r"[^0-9]", "", texto)
    if 0 < len(digitos) < 14:
        digitos = digitos.zfill(14)  # o Excel descarta zeros à esquerda
    if not cnpj_valido(digitos):
        raise ValueError("CNPJ inválido (confira os 14 dígitos e os dígitos verificadores).")
    return digitos


def _texto(obrigatorio_msg: str) -> Callable[[str], str]:
    def conv(texto: str) -> str:
        limpo = " ".join(texto.split())
        if not limpo:
            raise ValueError(obrigatorio_msg)
        if len(limpo) > MAX_TEXTO:
            raise ValueError(f"Texto longo demais (máximo de {MAX_TEXTO} caracteres).")
        return limpo
    return conv


def _opcional_texto(texto: str) -> str:
    limpo = " ".join(texto.split())
    if len(limpo) > MAX_TEXTO:
        raise ValueError(f"Texto longo demais (máximo de {MAX_TEXTO} caracteres).")
    return limpo


def _vocabulario(*permitidos: str, maiusculas: bool = False) -> Callable[[str], str]:
    def conv(texto: str) -> str:
        valor = texto.strip().lower()
        valor = valor.upper() if maiusculas else valor
        alvo = {p.upper() if maiusculas else p for p in permitidos}
        if valor not in alvo:
            raise ValueError("Valor não permitido. Use: " + ", ".join(sorted(alvo)) + ".")
        return valor
    return conv


def _competencia(texto: str) -> str:
    limpo = texto.strip()
    m = COMPETENCIA_AAAA_MM.fullmatch(limpo)
    ano, mes = (m.group(1), m.group(2)) if m else (None, None)
    if not m and (n := COMPETENCIA_MM_AAAA.fullmatch(limpo)):
        mes, ano = n.group(1), n.group(2)
    if ano is None or not ANO_MIN <= int(ano) <= ANO_MAX:
        raise ValueError("Competência inválida. Use AAAA-MM (como 2026-11) ou MM/AAAA.")
    return f"{ano}-{mes}"


def _dinheiro(texto: str) -> int:
    """Devolve centavos. Aceita 1500.75, 1.500,75 e R$ 10,00; recusa negativo e mais de 2 casas."""
    limpo = texto.replace("R$", "").strip().replace(" ", "")
    if "," in limpo:
        if not re.fullmatch(r"([0-9]{1,3}(\.[0-9]{3})+|[0-9]+),[0-9]+", limpo):
            raise ValueError("Valor inválido. Use um número, como 1500,75.")
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        d = Decimal(limpo)
    except InvalidOperation:
        raise ValueError("Valor inválido. Use um número, como 1500,75.") from None
    if not d.is_finite():
        raise ValueError("Valor inválido. Use um número, como 1500,75.")
    if d < 0:
        raise ValueError("O valor não pode ser negativo.")
    if d.as_tuple().exponent < -2:
        raise ValueError("O valor deve ter no máximo 2 casas decimais.")
    centavos = int(d.scaleb(2))
    if centavos >= MAX_CENTAVOS:
        raise ValueError("Valor grande demais.")
    return centavos


def _opcional(conv: Callable[[str], Any], padrao: Any = None) -> Callable[[str], Any]:
    def novo(texto: str) -> Any:
        return padrao if not texto.strip() else conv(texto)
    return novo


@dataclass(frozen=True)
class Coluna:
    nome: str
    conversor: Callable[[str], Any]
    obrigatoria: bool = True
    tipo_sql: str = "TEXT"


@dataclass(frozen=True)
class Dataset:
    nome: str
    rotulo: str
    colunas: tuple[Coluna, ...]
    chave_unica: tuple[str, ...] = ()
    tem_competencia: bool = False
    descricao: str = ""
    nomes: tuple[str, ...] = field(init=False, default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, "nomes", tuple(c.nome for c in self.colunas))


NATUREZAS = ("livro", "tributada_exceto_livros", "imune_exceto_livros", "aluguel_imune", "aluguel_tributado", "outras_operacoes")
CATEGORIAS = ("bem_servico_comum", "imovel_aliquota_reduzida", "livro", "sem_credito")
REGIMES = ("normal", "simples", "mei", "desconhecido")

DATASETS: dict[str, Dataset] = {
    d.nome: d
    for d in (
        Dataset(
            "estabelecimentos", "Estabelecimentos",
            (
                Coluna("cnpj", _cnpj),
                Coluna("nome", _texto("Informe o nome do estabelecimento.")),
                Coluna("tipo", _vocabulario("loja", "sels", "igreja", "escola", "outro")),
                Coluna("vende", _vocabulario("S", "N", maiusculas=True)),
                Coluna("enquadramento_imunidade", _opcional(_vocabulario("religiosa", "educacao", "assistencia", "nenhum")), False),
                Coluna("ativo", _opcional(_vocabulario("S", "N", maiusculas=True), "S"), False),
            ),
            chave_unica=("cnpj",),
            descricao="Cadastro e classificação dos CNPJs (vende S/N define quem tem atividade comercial).",
        ),
        Dataset(
            "operacoes_saida", "Operações de saída",
            (
                Coluna("cnpj", _cnpj),
                Coluna("competencia", _competencia),
                Coluna("natureza", _vocabulario(*NATUREZAS)),
                Coluna("valor_bruto", _dinheiro, True, "INTEGER"),
                Coluna("desconto", _opcional(_dinheiro, 0), False, "INTEGER"),
                Coluna("icms", _opcional(_dinheiro, 0), False, "INTEGER"),
            ),
            chave_unica=("cnpj", "competencia", "natureza"),
            tem_competencia=True,
            descricao="Vendas e receitas por CNPJ, mês e natureza. Dízimos e ofertas não entram.",
        ),
        Dataset(
            "compras_creditaveis", "Compras com chance de crédito",
            (
                Coluna("cnpj", _cnpj),
                Coluna("competencia", _competencia),
                Coluna("categoria", _vocabulario(*CATEGORIAS)),
                Coluna("valor", _dinheiro, True, "INTEGER"),
                Coluna("fornecedor_cnpj", _opcional(_cnpj), False),
                Coluna("fornecedor_regime", _opcional(_vocabulario(*REGIMES), "desconhecido"), False),
            ),
            tem_competencia=True,
            descricao="Compras (bens e serviços tomados) por CNPJ comprador, mês e categoria de crédito.",
        ),
        Dataset(
            "lancamentos_cbs", "Lançamentos de CBS",
            (
                Coluna("competencia", _competencia),
                Coluna("tipo", _vocabulario("debito", "credito", "pagamento", "estorno")),
                Coluna("valor", _dinheiro, True, "INTEGER"),
                Coluna("cnpj", _opcional(_cnpj), False),
                Coluna("conta", _opcional(_opcional_texto, ""), False),
                Coluna("documento", _opcional(_opcional_texto, ""), False),
            ),
            tem_competencia=True,
            descricao="Saldos e pagamentos de CBS na contabilidade, para a conciliação com a Receita.",
        ),
    )
}


def normalizar_nome_coluna(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    return sem_acento.strip().lower().replace(" ", "_")


def verificar_cabecalho(dataset: Dataset, colunas: list[str]) -> list[ErroImportacao]:
    presentes = {normalizar_nome_coluna(c) for c in colunas}
    faltando = [c.nome for c in dataset.colunas if c.obrigatoria and c.nome not in presentes]
    if not faltando:
        return []
    return [ErroImportacao(1, None, "Faltam colunas obrigatórias no cabeçalho: " + ", ".join(faltando) + ".")]


def validar(dataset: Dataset, linhas: list[dict[str, str]]) -> tuple[list[dict[str, Any]], list[ErroImportacao]]:
    """Valida e normaliza as linhas. A linha 1 do arquivo é o cabeçalho, então os dados começam na 2."""
    validas: list[dict[str, Any]] = []
    erros: list[ErroImportacao] = []
    vistas: dict[tuple, int] = {}
    for indice, bruta in enumerate(linhas, start=2):
        normalizada = {normalizar_nome_coluna(k): ("" if v is None else str(v)) for k, v in bruta.items()}
        linha: dict[str, Any] = {}
        n_erros = len(erros)
        for coluna in dataset.colunas:
            texto = normalizada.get(coluna.nome, "")
            if coluna.obrigatoria and not texto.strip():
                erros.append(ErroImportacao(indice, coluna.nome, "Campo obrigatório em branco."))
                continue
            try:
                linha[coluna.nome] = coluna.conversor(texto)
            except ValueError as e:
                erros.append(ErroImportacao(indice, coluna.nome, str(e)))
        if len(erros) == n_erros and dataset.chave_unica:
            chave = tuple(linha[c] for c in dataset.chave_unica)
            if chave in vistas:
                erros.append(ErroImportacao(indice, dataset.chave_unica[0], f"Linha duplicada (igual à linha {vistas[chave]})."))
            else:
                vistas[chave] = indice
        if len(erros) == n_erros:
            validas.append(linha)
    return validas, erros

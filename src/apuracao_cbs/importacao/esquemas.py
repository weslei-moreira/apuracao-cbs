"""Esquemas, vocabulário e validação dos quatro arquivos de importação da contabilidade."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

MAX_TEXTO = 200
COMPETENCIA_AAAA_MM = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")
COMPETENCIA_MM_AAAA = re.compile(r"(0[1-9]|1[0-2])/([0-9]{4})")
ANO_MIN, ANO_MAX = 2020, 2100
MAX_CENTAVOS = 10**16  # teto de sanidade: 100 trilhões de reais


def normalizar_nome_coluna(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    return sem_acento.strip().lower().replace(" ", "_")


@dataclass(frozen=True)
class ErroImportacao:
    linha: int  # número da linha no arquivo (cabeçalho = 1)
    coluna: str | None
    mensagem: str


def _valor_char(c: str) -> int:
    return ord(c) - 48  # dígitos 0-9 e letras A-Z (CNPJ alfanumérico, IN RFB 2.229/2024)


def calcular_dv(base12: str) -> str:
    """Dígitos verificadores (módulo 11) de uma base de 12 posições, numérica ou alfanumérica."""
    def dv(base: str) -> int:
        pesos = list(range(len(base) - 7, 1, -1)) + list(range(9, 1, -1))
        resto = sum(_valor_char(c) * p for c, p in zip(base, pesos)) % 11
        return 0 if resto < 2 else 11 - resto

    d1 = dv(base12)
    return f"{d1}{dv(base12 + str(d1))}"


def _limpar_cnpj(texto: str) -> str:
    return re.sub(r"[.\-/\s]", "", texto).upper()


def cnpj_valido(texto: str) -> bool:
    c = _limpar_cnpj(texto)
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", c) or (c.isdigit() and len(set(c)) == 1):
        return False
    return c[12:] == calcular_dv(c[:12])


# ---- conversores: texto -> valor normalizado, ou ValueError em português --------------
def _cnpj(texto: str) -> str:
    c = _limpar_cnpj(texto)
    if c.isdigit() and 0 < len(c) < 14:
        c = c.zfill(14)  # o Excel descarta zeros à esquerda
    if not cnpj_valido(c):
        raise ValueError("CNPJ inválido (confira os 14 caracteres e os dígitos verificadores).")
    return c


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
    """Aceita o valor sem distinguir acento nem caixa ("Educação" = "educacao")."""
    mapa = {normalizar_nome_coluna(p): (p.upper() if maiusculas else p) for p in permitidos}

    def conv(texto: str) -> str:
        valor = mapa.get(normalizar_nome_coluna(texto))
        if valor is None:
            raise ValueError("Valor não permitido. Use: " + ", ".join(sorted(mapa.values())) + ".")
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
    if limpo.startswith("-") and re.fullmatch(r"-[0-9]+(\.[0-9]+)?", limpo):
        raise ValueError("O valor não pode ser negativo.")
    if not re.fullmatch(r"[0-9]+(\.[0-9]{1,2})?", limpo):
        raise ValueError("Valor inválido. Use um número com até 2 casas decimais, como 1500,75.")
    d = Decimal(limpo)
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
                Coluna("tipo", _vocabulario("loja", "sels", "igreja", "escola", "assistencia", "outro")),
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


def verificar_cabecalho(dataset: Dataset, colunas: list[str]) -> list[ErroImportacao]:
    normalizadas = [normalizar_nome_coluna(c) for c in colunas if str(c).strip()]
    repetidas = sorted({c for c in normalizadas if normalizadas.count(c) > 1})
    if repetidas:
        return [ErroImportacao(1, None, "Colunas repetidas no cabeçalho: " + ", ".join(repetidas) + ".")]
    presentes = set(normalizadas)
    faltando = [c.nome for c in dataset.colunas if c.obrigatoria and c.nome not in presentes]
    if not faltando:
        return []
    return [ErroImportacao(1, None, "Faltam colunas obrigatórias no cabeçalho: " + ", ".join(faltando) + ".")]


MSG_EXCESSO = (
    "A linha tem mais colunas preenchidas que o cabeçalho. Se você usou vírgula como separador "
    "(ou vírgula decimal sem aspas), salve o arquivo com ';' (ponto e vírgula)."
)


def validar(
    dataset: Dataset, linhas: list[dict[str, str]], raiz: str | None = None
) -> tuple[list[dict[str, Any]], list[ErroImportacao]]:
    """Valida e normaliza as linhas. A linha 1 do arquivo é o cabeçalho, então os dados começam na 2."""
    validas: list[dict[str, Any]] = []
    erros: list[ErroImportacao] = []
    vistas: dict[tuple, int] = {}
    for indice, bruta in enumerate(linhas, start=2):
        if bruta.get("__excesso__"):
            erros.append(ErroImportacao(indice, None, MSG_EXCESSO))
            continue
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
                continue
            if raiz and coluna.nome == "cnpj" and linha["cnpj"] and not linha["cnpj"].startswith(raiz):
                erros.append(ErroImportacao(
                    indice, "cnpj", f"CNPJ de outra raiz (a raiz configurada é {raiz}). Confira o arquivo."))
        if len(erros) == n_erros and dataset.chave_unica:
            chave = tuple(linha[c] for c in dataset.chave_unica)
            if chave in vistas:
                erros.append(ErroImportacao(indice, dataset.chave_unica[0], f"Linha duplicada (igual à linha {vistas[chave]})."))
            else:
                vistas[chave] = indice
        if len(erros) == n_erros:
            validas.append(linha)
    return validas, erros

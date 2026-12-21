"""Explorador: o que a credencial enxerga no Databricks. Só leitura.

O SQL digitado pelo usuário passa por `so_leitura`: um único SELECT, embrulhado numa subconsulta. Ali dentro,
INSERT, DELETE, DROP e afins são erro de sintaxe. A trava é do programa porque o token pessoal pode gravar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from apuracao_cbs.databricks.cliente import ClienteDatabricks, ErroDatabricks, entre_crases

MAX_LISTA = 2000
MAX_AMOSTRA = 50
MAX_CELULA = 200
MAX_RESULTADO = 500  # linhas mostradas de uma consulta digitada
MAX_SQL = 50_000
# textos entre aspas, nomes entre crases e comentários: o que há dentro deles não é comando
_LITERAIS = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`[^`]*`|--[^\n]*|/\*.*?\*/""", re.DOTALL)
_FORA = "table_schema <> 'information_schema'"


@dataclass(frozen=True)
class ItemTabela:
    catalogo: str
    esquema: str
    nome: str
    tipo: str
    comentario: str
    coluna: str = ""  # preenchida só na busca por coluna


@dataclass(frozen=True)
class ColunaTabela:
    nome: str
    tipo: str
    comentario: str


def _alvo(catalogo: str, esquema: str, tabela: str) -> str:
    return ".".join(entre_crases(n) for n in (catalogo, esquema, tabela))


def _itens(linhas: list[list[str | None]]) -> list[ItemTabela]:
    return [ItemTabela(*(v or "" for v in l)) for l in linhas]


def resumo_catalogos(c: ClienteDatabricks) -> list[tuple[str, int]]:
    """Catálogos visíveis e quantas tabelas e views de cada um a credencial enxerga."""
    contagem = {l[0]: int(l[1] or 0) for l in c.consultar(
        f"SELECT table_catalog, COUNT(*) FROM system.information_schema.tables WHERE {_FORA} GROUP BY 1")}
    return [(nome, contagem.get(nome, 0)) for nome in c.catalogos()]


def listar(c: ClienteDatabricks, catalogo: str) -> list[ItemTabela]:
    return _itens(c.consultar(
        f"SELECT table_catalog, table_schema, table_name, table_type, comment "
        f"FROM {entre_crases(catalogo)}.information_schema.tables WHERE {_FORA} ORDER BY 2, 3 LIMIT {MAX_LISTA}"))


def buscar(c: ClienteDatabricks, termo: str, em: str) -> list[ItemTabela]:
    """Procura em todos os catálogos, pelo nome (da tabela, do esquema ou do catálogo) ou pela descrição da tabela ou da coluna."""
    if em == "coluna":
        sql = ("SELECT table_catalog, table_schema, table_name, '', comment, column_name "
               f"FROM system.information_schema.columns WHERE {_FORA} "
               "AND (contains(lower(column_name), lower(:termo)) OR contains(lower(COALESCE(comment, '')), lower(:termo))) "
               f"ORDER BY 1, 2, 3, 6 LIMIT {MAX_LISTA}")
    else:
        sql = ("SELECT table_catalog, table_schema, table_name, table_type, comment "
               f"FROM system.information_schema.tables WHERE {_FORA} "
               "AND (contains(lower(table_name), lower(:termo)) OR contains(lower(table_schema), lower(:termo)) "
               "OR contains(lower(table_catalog), lower(:termo)) OR contains(lower(COALESCE(comment, '')), lower(:termo))) "
               f"ORDER BY 1, 2, 3 LIMIT {MAX_LISTA}")
    return _itens(c.consultar(sql, {"termo": termo}))


def descrever(c: ClienteDatabricks, catalogo: str, esquema: str, tabela: str) -> list[ColunaTabela]:
    return [ColunaTabela(*(v or "" for v in l)) for l in c.consultar(
        f"SELECT column_name, full_data_type, comment FROM {entre_crases(catalogo)}.information_schema.columns "
        "WHERE table_schema = :esquema AND table_name = :tabela ORDER BY ordinal_position",
        {"esquema": esquema, "tabela": tabela})]


def primeira_tabela(c: ClienteDatabricks, catalogo: str) -> tuple[str, str] | None:
    linhas = c.consultar(
        f"SELECT table_schema, MIN(table_name) FROM system.information_schema.tables WHERE {_FORA} "
        "AND table_catalog = :catalogo GROUP BY table_schema ORDER BY 1 LIMIT 1", {"catalogo": catalogo})
    return (linhas[0][0] or "", linhas[0][1] or "") if linhas else None


def tem_dados(c: ClienteDatabricks, catalogo: str, esquema: str, tabela: str) -> bool:
    return bool(c.consultar(f"SELECT 1 FROM {_alvo(catalogo, esquema, tabela)} LIMIT 1"))


def contar(c: ClienteDatabricks, catalogo: str, esquema: str, tabela: str) -> int:
    linhas = c.consultar(f"SELECT COUNT(*) FROM {_alvo(catalogo, esquema, tabela)}")
    return int(linhas[0][0] or 0) if linhas else 0


def amostra(c: ClienteDatabricks, catalogo: str, esquema: str, tabela: str, colunas: list[str],
            coluna_filtro: str = "", texto: str = "") -> list[list[str | None]]:
    """Até 50 linhas, com as células cortadas. O filtro é “a coluna contém o texto”."""
    if not colunas:
        raise ErroDatabricks("Não encontrei as colunas dessa tabela.")
    selecao = ", ".join(f"substr(CAST({entre_crases(n)} AS STRING), 1, {MAX_CELULA}) AS c{i}" for i, n in enumerate(colunas))
    sql, parametros = f"SELECT {selecao} FROM {_alvo(catalogo, esquema, tabela)}", {}
    if texto:
        if coluna_filtro not in colunas:
            raise ErroDatabricks("Escolha a coluna em que o texto deve ser procurado.")
        sql += f" WHERE contains(lower(CAST({entre_crases(coluna_filtro)} AS STRING)), lower(:texto))"
        parametros = {"texto": texto}
    return c.consultar(f"{sql} LIMIT {MAX_AMOSTRA}", parametros)


@dataclass(frozen=True)
class Resultado:
    colunas: list[tuple[str, str]]  # (nome, tipo)
    linhas: list[list[str | None]]
    cortado: bool


def so_leitura(sql: str) -> str:
    """Devolve o SELECT digitado dentro de uma subconsulta com limite de linhas, ou recusa."""
    sql = sql.strip()
    if len(sql) > MAX_SQL:
        raise ErroDatabricks("A consulta é grande demais.")
    # mesmo tamanho do original, para a posição de um servir no outro
    limpo = _LITERAIS.sub(lambda m: (" " if m[0][:2] in ("--", "/*") else "x") * len(m[0]), sql).rstrip()
    if limpo.endswith(";"):
        limpo = limpo[:-1]
        sql = sql[:len(limpo)]
    if not limpo.strip():
        raise ErroDatabricks("Escreva uma consulta.")
    if ";" in limpo:
        raise ErroDatabricks("Escreva uma consulta por vez, sem ponto e vírgula no meio.")
    if not re.match(r"[\s(]*(SELECT|WITH)\b", limpo, re.IGNORECASE):
        raise ErroDatabricks("Aqui só entram consultas de leitura: comece com SELECT ou WITH. "
                             "Nada que grave, altere ou apague é enviado ao Databricks.")
    # o texto começa na primeira linha para o número da linha no erro do Databricks bater com o digitado;
    # a quebra antes do parêntese impede que um comentário “--” no fim o engula
    return f"SELECT * FROM ({sql}\n) AS consulta LIMIT {MAX_RESULTADO + 1}"


def consultar(c: ClienteDatabricks, sql: str) -> Resultado:
    colunas, linhas = c.consultar_com_colunas(so_leitura(sql))
    return Resultado(colunas, linhas[:MAX_RESULTADO], len(linhas) > MAX_RESULTADO)


def modelos(catalogo: str, esquema: str, tabela: str, colunas: list[ColunaTabela]) -> list[tuple[str, str]]:
    """Consultas prontas para conferir se a tabela está completa. O usuário pode editar antes de rodar."""
    alvo = _alvo(catalogo, esquema, tabela)
    prontas = [("Primeiras linhas", f"SELECT *\nFROM {alvo}\nLIMIT 100")]
    if colunas:
        contas = ",\n    ".join(
            f"COUNT(NULLIF(TRIM(CAST({entre_crases(x.nome)} AS STRING)), '')) AS c{i}" for i, x in enumerate(colunas))
        pares = ", ".join("'" + x.nome.replace("\\", "\\\\").replace("'", "\\'") + f"', c{i}" for i, x in enumerate(colunas))
        prontas.append(("Preenchimento das colunas", (
            "SELECT coluna, preenchidas, total - preenchidas AS em_branco,\n"
            "  ROUND(100 * preenchidas / NULLIF(total, 0), 1) AS percentual_preenchido\n"
            f"FROM (\n  SELECT total, stack({len(colunas)}, {pares}) AS (coluna, preenchidas)\n"
            f"  FROM (\n    SELECT COUNT(*) AS total,\n    {contas}\n    FROM {alvo}\n  )\n)\nORDER BY percentual_preenchido")))
    data = next((x.nome for x in colunas if x.tipo.lower().startswith(("date", "timestamp"))), None)
    if data:
        prontas.append(("Linhas por mês", (
            f"SELECT date_format({entre_crases(data)}, 'yyyy-MM') AS mes, COUNT(*) AS linhas\n"
            f"FROM {alvo}\nGROUP BY 1\nORDER BY 1")))
    return prontas

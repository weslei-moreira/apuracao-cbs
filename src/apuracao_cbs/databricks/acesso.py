"""Guarda, neste computador, o que a credencial consegue ler no Databricks.

A lista do Databricks inclui tabelas que a credencial só sabe que existem (permissão BROWSE). A certeza vem
de tentar ler uma linha. Só ficam guardados nomes e situação, nunca dados. Uma negativa do catálogo ou do
esquema inteiro vira uma linha só (com o esquema e/ou a tabela em branco) e poupa testar tabela por tabela.

Tudo leva a data do teste: é a foto daquele momento. A quantidade de linhas fica em tabela separada.
"""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from apuracao_cbs.dados.banco import Banco

NEGADA = "negada"
_CRIAR = """CREATE TABLE IF NOT EXISTS databricks_acesso (
    catalogo TEXT NOT NULL, esquema TEXT NOT NULL, tabela TEXT NOT NULL, situacao TEXT NOT NULL,
    testada_em TEXT, PRIMARY KEY (catalogo, esquema, tabela))"""
_CRIAR_LINHAS = """CREATE TABLE IF NOT EXISTS databricks_linhas (
    catalogo TEXT NOT NULL, esquema TEXT NOT NULL, tabela TEXT NOT NULL, linhas INTEGER, contada_em TEXT NOT NULL,
    PRIMARY KEY (catalogo, esquema, tabela))"""
_USO = re.compile(r"USE (CATALOG|SCHEMA) on \w+ (\S+)", re.IGNORECASE)


@dataclass(frozen=True)
class Contagem:
    linhas: int | None  # None: tentou e não conseguiu contar (passou do tempo)
    contada_em: str  # dd/mm/aaaa hh:mm


def _agora() -> str:
    return datetime.now().strftime("%d/%m/%Y %H:%M")


def negativa(mensagem: str, catalogo: str, esquema: str) -> str | None:
    """None se não é falta de permissão; senão, o alcance: “catalogo”, “esquema” ou “tabela”."""
    if not any(p in mensagem.upper() for p in ("INSUFFICIENT_PERMISSIONS", "PERMISSION_DENIED")):
        return None
    for nivel, nome in _USO.findall(mensagem):
        # uma view pode falhar por causa de OUTRO esquema: só vale para todos se o nome for o desta tabela
        limpo = re.sub(r"[`'\"]", "", nome).rstrip(".,;").lower()
        if nivel.upper() == "CATALOG" and limpo == catalogo.lower():
            return "catalogo"
        if nivel.upper() == "SCHEMA" and limpo in (f"{catalogo}.{esquema}".lower(), esquema.lower()):
            return "esquema"
    return "tabela"


class AcessoDatabricks:
    def __init__(self, banco: Banco) -> None:
        self._banco = banco

    def _conectar(self):
        con = self._banco.conectar()
        con.execute(_CRIAR)
        con.execute(_CRIAR_LINHAS)
        if "testada_em" not in {l[1] for l in con.execute("PRAGMA table_info(databricks_acesso)")}:
            con.execute("ALTER TABLE databricks_acesso ADD COLUMN testada_em TEXT")  # criada antes de guardar a data
        return closing(con)

    def ler(self) -> dict[tuple[str, str, str], str]:
        with self._conectar() as con:
            return {(l[0], l[1], l[2]): l[3] for l in con.execute(
                "SELECT catalogo, esquema, tabela, situacao FROM databricks_acesso")}

    def testes(self) -> dict[tuple[str, str, str], str]:
        """Quando cada tabela foi testada. Fica de fora a testada antes de o programa guardar a data."""
        with self._conectar() as con:
            return {(l[0], l[1], l[2]): l[3] for l in con.execute(
                "SELECT catalogo, esquema, tabela, testada_em FROM databricks_acesso WHERE testada_em IS NOT NULL")}

    def gravar(self, catalogo: str, esquema: str, tabela: str, situacao: str, alcance: str = "tabela") -> str:
        """Devolve a data do teste."""
        agora = _agora()
        chave = (catalogo, "" if alcance == "catalogo" else esquema, tabela if alcance == "tabela" else "")
        with self._conectar() as con, con:
            if situacao != NEGADA:  # leu uma tabela: a negativa geral antiga não vale mais
                con.execute("DELETE FROM databricks_acesso WHERE catalogo = ? AND esquema IN ('', ?) AND tabela = ''",
                            (catalogo, esquema))
            # mudou de vazia para com dados (ou o contrário): a contagem antiga contradiz o teste novo
            con.execute("DELETE FROM databricks_linhas WHERE (catalogo, esquema, tabela) IN (SELECT catalogo, esquema, "
                        "tabela FROM databricks_acesso WHERE catalogo = ? AND esquema = ? AND tabela = ? AND situacao <> ?)",
                        (*chave, situacao))
            con.execute("INSERT OR REPLACE INTO databricks_acesso (catalogo, esquema, tabela, situacao, testada_em) "
                        "VALUES (?, ?, ?, ?, ?)", (*chave, situacao, agora))
        return agora

    def contagens(self) -> dict[tuple[str, str, str], Contagem]:
        with self._conectar() as con:
            return {(l[0], l[1], l[2]): Contagem(l[3], l[4]) for l in con.execute(
                "SELECT catalogo, esquema, tabela, linhas, contada_em FROM databricks_linhas")}

    def gravar_contagem(self, catalogo: str, esquema: str, tabela: str, linhas: int | None) -> Contagem:
        contagem = Contagem(linhas, _agora())
        with self._conectar() as con, con:
            con.execute("INSERT OR REPLACE INTO databricks_linhas (catalogo, esquema, tabela, linhas, contada_em) "
                        "VALUES (?, ?, ?, ?, ?)", (catalogo, esquema, tabela, contagem.linhas, contagem.contada_em))
        return contagem

    def limpar(self) -> None:
        with self._conectar() as con, con:
            con.execute("DELETE FROM databricks_acesso")
            con.execute("DELETE FROM databricks_linhas")


def situacao_de(acesso: dict[tuple[str, str, str], str], catalogo: str, esquema: str = "", tabela: str = "") -> str:
    """“tem”, “vazia”, “negada” ou "" (ainda não testada)."""
    for chave in ((catalogo, "", ""), (catalogo, esquema, ""), (catalogo, esquema, tabela)):
        if acesso.get(chave) == NEGADA:
            return NEGADA
    return acesso.get((catalogo, esquema, tabela), "")

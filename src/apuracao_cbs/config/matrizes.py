"""Cadastro de matrizes: código da entidade na base do grupo, raiz do CNPJ (8 dígitos) e acrônimo."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from apuracao_cbs.dados.banco import Banco


class MatrizInvalida(ValueError):
    """Mensagem em português que pode ir para a tela."""


@dataclass(frozen=True)
class Matriz:
    cod_entidade: str
    raiz: str
    acronimo: str


def validar(cod_entidade: str, raiz: str, acronimo: str) -> Matriz:
    cod = (cod_entidade or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,20}", cod):
        raise MatrizInvalida("O código da entidade deve ter de 1 a 20 letras, números ou hífens, sem espaço.")
    digitos = re.sub(r"[.\-/\s]", "", raiz or "")
    if not re.fullmatch(r"[0-9]{8}", digitos):
        raise MatrizInvalida("A raiz do CNPJ deve ter exatamente 8 dígitos (os 8 primeiros do CNPJ).")
    sigla = " ".join((acronimo or "").split())
    if not 1 <= len(sigla) <= 30 or not sigla.isprintable():
        raise MatrizInvalida("O acrônimo deve ter de 1 a 30 caracteres.")
    return Matriz(cod, digitos, sigla)


class Matrizes:
    def __init__(self, banco: Banco) -> None:
        self._banco = banco

    def listar(self) -> list[Matriz]:
        with closing(self._banco.conectar()) as con:
            return [Matriz(*l) for l in con.execute(
                "SELECT cod_entidade, raiz, acronimo FROM matrizes ORDER BY acronimo, cod_entidade")]

    def salvar(self, matriz: Matriz) -> Matriz | None:
        """Inclui ou, se o código já existe, atualiza. Uma raiz só pode pertencer a uma matriz.
        Devolve a matriz anterior desse código (None se é nova)."""
        try:
            with closing(self._banco.conectar()) as con, con:
                outra = con.execute("SELECT cod_entidade FROM matrizes WHERE raiz = ? AND cod_entidade <> ?",
                                    (matriz.raiz, matriz.cod_entidade)).fetchone()
                if outra:
                    raise MatrizInvalida(f"A raiz {matriz.raiz} já está cadastrada no código {outra[0]}.")
                anterior = con.execute("SELECT cod_entidade, raiz, acronimo FROM matrizes WHERE cod_entidade = ?",
                                       (matriz.cod_entidade,)).fetchone()
                con.execute(
                    "INSERT INTO matrizes (cod_entidade, raiz, acronimo) VALUES (?, ?, ?) "
                    "ON CONFLICT(cod_entidade) DO UPDATE SET raiz = excluded.raiz, acronimo = excluded.acronimo",
                    (matriz.cod_entidade, matriz.raiz, matriz.acronimo))
                return Matriz(*anterior) if anterior else None
        except sqlite3.IntegrityError:  # outro envio cadastrou a mesma raiz no meio tempo
            raise MatrizInvalida(f"A raiz {matriz.raiz} já está cadastrada em outro código.") from None

    def remover(self, cod_entidade: str) -> bool:
        """Só tira da lista. Entidades já importadas e a configuração não mudam."""
        with closing(self._banco.conectar()) as con, con:
            return con.execute("DELETE FROM matrizes WHERE cod_entidade = ?", (cod_entidade,)).rowcount > 0

"""Importação das tabelas da contabilidade: prévia, conflitos, substituição atômica e histórico."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.esquemas import (
    DATASETS,
    Dataset,
    ErroImportacao,
    validar,
    verificar_cabecalho,
)


class ImportacaoInvalida(Exception):
    def __init__(self, erros: list[ErroImportacao]) -> None:
        super().__init__(f"{len(erros)} erro(s) no arquivo; nada foi gravado.")
        self.erros = erros


class ConflitoImportacao(Exception):
    def __init__(self, competencias: list[str]) -> None:
        super().__init__("Já há dados importados para: " + ", ".join(competencias))
        self.competencias = competencias


@dataclass(frozen=True)
class Previa:
    validas: int
    erros: list[ErroImportacao]
    competencias_existentes: list[str]
    fora_da_raiz: int


@dataclass(frozen=True)
class ResultadoImportacao:
    inseridas: int
    substituidas: int
    fora_da_raiz: int
    importacao_id: int


@dataclass(frozen=True)
class RegistroImportacao:
    id: int
    dataset: str
    arquivo: str
    importada_em: datetime
    linhas: int
    substituiu: bool


def _dataset(nome: str) -> Dataset:
    if nome not in DATASETS:
        raise ValueError(f"Tabela de importação desconhecida: {nome}")
    return DATASETS[nome]


def _fora_da_raiz(linhas: list[dict[str, Any]], raiz: str) -> int:
    return sum(1 for l in linhas if l.get("cnpj") and not str(l["cnpj"]).startswith(raiz))


class ServicoImportacao:
    def __init__(self, banco: Banco) -> None:
        self._banco = banco

    # ---- consulta ---------------------------------------------------------------
    def _validar(self, d: Dataset, cabecalho: list[str], linhas: list[dict[str, str]]):
        erros = verificar_cabecalho(d, cabecalho)
        if erros:
            return [], erros
        return validar(d, linhas)

    def _competencias_existentes(self, con, d: Dataset, raiz: str, linhas: list[dict[str, Any]]) -> list[str]:
        if not d.tem_competencia or not linhas:
            return []
        no_arquivo = sorted({l["competencia"] for l in linhas})
        marcas = ",".join("?" for _ in no_arquivo)
        achadas = con.execute(
            f"SELECT DISTINCT competencia FROM imp_{d.nome} WHERE raiz = ? AND competencia IN ({marcas}) ORDER BY competencia",
            [raiz, *no_arquivo],
        ).fetchall()
        return [a[0] for a in achadas]

    def previa(self, dataset: str, cabecalho: list[str], linhas: list[dict[str, str]], raiz: str) -> Previa:
        d = _dataset(dataset)
        validas, erros = self._validar(d, cabecalho, linhas)
        with closing(self._banco.conectar()) as con:
            existentes = self._competencias_existentes(con, d, raiz, validas) if not erros else []
        return Previa(len(validas), erros, existentes, _fora_da_raiz(validas, raiz))

    def ler(self, dataset: str, raiz: str) -> list[dict[str, Any]]:
        d = _dataset(dataset)
        with closing(self._banco.conectar()) as con:
            linhas = con.execute(f"SELECT * FROM imp_{d.nome} WHERE raiz = ? ORDER BY id", (raiz,)).fetchall()
        return [{k: l[k] for k in d.nomes} for l in linhas]

    def contagens(self, raiz: str) -> dict[str, int]:
        with closing(self._banco.conectar()) as con:
            return {
                nome: con.execute(f"SELECT COUNT(*) FROM imp_{nome} WHERE raiz = ?", (raiz,)).fetchone()[0]
                for nome in DATASETS
            }

    def historico(self, raiz: str, limite: int = 50) -> list[RegistroImportacao]:
        with closing(self._banco.conectar()) as con:
            linhas = con.execute(
                "SELECT * FROM importacoes WHERE raiz = ? ORDER BY id DESC LIMIT ?", (raiz, limite)
            ).fetchall()
        return [
            RegistroImportacao(l["id"], l["dataset"], l["arquivo"], datetime.fromisoformat(l["importada_em"]),
                               l["linhas"], bool(l["substituiu"]))
            for l in linhas
        ]

    # ---- gravação ---------------------------------------------------------------
    def importar(
        self, dataset: str, cabecalho: list[str], linhas: list[dict[str, str]],
        arquivo: str, raiz: str, substituir: bool = False,
    ) -> ResultadoImportacao:
        d = _dataset(dataset)
        validas, erros = self._validar(d, cabecalho, linhas)
        if erros:
            raise ImportacaoInvalida(erros)
        con = self._banco.conectar()
        con.isolation_level = None  # transação manual: tudo ou nada
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                existentes = self._competencias_existentes(con, d, raiz, validas)
                if existentes and not substituir:
                    raise ConflitoImportacao(existentes)
                substituidas = self._apagar(con, d, raiz, validas)
                agora = datetime.now(timezone.utc).isoformat()
                importacao_id = con.execute(
                    "INSERT INTO importacoes (dataset, arquivo, raiz, importada_em, linhas, substituiu)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (d.nome, arquivo[:200], raiz, agora, len(validas), 1 if substituidas else 0),
                ).lastrowid
                self._inserir(con, d, validas, importacao_id, raiz)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        finally:
            con.close()
        return ResultadoImportacao(len(validas), substituidas, _fora_da_raiz(validas, raiz), importacao_id)

    @staticmethod
    def _apagar(con, d: Dataset, raiz: str, validas: list[dict[str, Any]]) -> int:
        if d.tem_competencia:
            competencias = sorted({l["competencia"] for l in validas})
            marcas = ",".join("?" for _ in competencias)
            cur = con.execute(
                f"DELETE FROM imp_{d.nome} WHERE raiz = ? AND competencia IN ({marcas})", [raiz, *competencias]
            )
        else:  # estabelecimentos: atualiza pelo CNPJ
            cnpjs = sorted({l["cnpj"] for l in validas})
            marcas = ",".join("?" for _ in cnpjs)
            cur = con.execute(f"DELETE FROM imp_{d.nome} WHERE raiz = ? AND cnpj IN ({marcas})", [raiz, *cnpjs])
        return cur.rowcount

    @staticmethod
    def _inserir(con, d: Dataset, validas: list[dict[str, Any]], importacao_id: int, raiz: str) -> None:
        colunas = ", ".join(("importacao_id", "raiz", *d.nomes))
        marcas = ", ".join("?" for _ in range(len(d.nomes) + 2))
        con.executemany(
            f"INSERT INTO imp_{d.nome} ({colunas}) VALUES ({marcas})",
            [(importacao_id, raiz, *(l[n] for n in d.nomes)) for l in validas],
        )

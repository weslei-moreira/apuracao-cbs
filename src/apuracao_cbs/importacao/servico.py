"""Importação das tabelas da contabilidade: prévia, conflitos, substituição atômica e histórico."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from itertools import chain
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


@dataclass(frozen=True)
class ResultadoImportacao:
    inseridas: int
    substituidas: int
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


class ServicoImportacao:
    def __init__(self, banco: Banco) -> None:
        self._banco = banco

    # ---- consulta ---------------------------------------------------------------
    def _validar(self, d: Dataset, cabecalho: list[str], linhas: list[dict[str, str]], raiz: str):
        erros = verificar_cabecalho(d, cabecalho)
        if erros:
            return [], erros
        if not linhas:
            return [], [ErroImportacao(2, None, "O arquivo está sem linhas de dados abaixo do cabeçalho.")]
        return validar(d, linhas, raiz)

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
        validas, erros = self._validar(d, cabecalho, linhas, raiz)
        with closing(self._banco.conectar()) as con:
            existentes = self._competencias_existentes(con, d, raiz, validas) if not erros else []
        return Previa(len(validas), erros, existentes)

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

    def atualizar_estabelecimento(self, raiz: str, cnpj: str, dados: dict[str, str]) -> list[ErroImportacao]:
        """Edita o cadastro de um estabelecimento já importado. Devolve os erros (e não grava) se houver."""
        d = DATASETS["estabelecimentos"]
        linha = {"cnpj": cnpj, **{k: dados.get(k, "") for k in d.nomes if k != "cnpj"}}
        validas, erros = validar(d, [linha], raiz)
        if erros:
            return erros
        v = validas[0]
        with closing(self._banco.conectar()) as con, con:
            cur = con.execute(
                "UPDATE imp_estabelecimentos SET nome = ?, tipo = ?, vende = ?, enquadramento_imunidade = ?, ativo = ?"
                " WHERE raiz = ? AND cnpj = ?",
                (v["nome"], v["tipo"], v["vende"], v["enquadramento_imunidade"], v["ativo"], raiz, cnpj),
            )
            if cur.rowcount == 0:
                raise LookupError("Estabelecimento não encontrado nesta raiz.")
        return []

    # ---- gravação ---------------------------------------------------------------
    def importar(
        self, dataset: str, cabecalho: list[str], linhas: list[dict[str, str]],
        arquivo: str, raiz: str, substituir: bool = False,
    ) -> ResultadoImportacao:
        return self.importar_lote({dataset: (cabecalho, linhas)}, arquivo, raiz, substituir)

    def importar_lote(
        self, pacotes: dict[str, tuple[list[str], list[dict[str, str]]]],
        arquivo: str, raiz: str, substituir: bool = False,
    ) -> ResultadoImportacao:
        """Grava todas as tabelas do pacote numa única transação: ou entram todas, ou nenhuma."""
        preparados: list[tuple[Dataset, list[dict[str, Any]]]] = []
        erros: list[ErroImportacao] = []
        for nome, (cabecalho, linhas) in pacotes.items():
            d = _dataset(nome)
            validas, e = self._validar(d, cabecalho, linhas, raiz)
            if e:
                prefixo = f"[{d.rotulo}] " if len(pacotes) > 1 else ""
                erros += [ErroImportacao(x.linha, x.coluna, prefixo + x.mensagem) for x in e]
            else:
                preparados.append((d, validas))
        if erros:
            raise ImportacaoInvalida(erros)
        con = self._banco.conectar()
        con.isolation_level = None  # transação manual: tudo ou nada
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                existentes = sorted(set(chain.from_iterable(
                    self._competencias_existentes(con, d, raiz, validas) for d, validas in preparados)))
                if existentes and not substituir:
                    raise ConflitoImportacao(existentes)
                agora = datetime.now(timezone.utc).isoformat()
                inseridas = substituidas = 0
                primeiro_id = 0
                for d, validas in preparados:
                    apagadas = self._apagar(con, d, raiz, validas)
                    importacao_id = con.execute(
                        "INSERT INTO importacoes (dataset, arquivo, raiz, importada_em, linhas, substituiu)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (d.nome, arquivo[:200], raiz, agora, len(validas), 1 if apagadas else 0),
                    ).lastrowid
                    self._inserir(con, d, validas, importacao_id, raiz)
                    inseridas += len(validas)
                    substituidas += apagadas
                    primeiro_id = primeiro_id or importacao_id
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        finally:
            con.close()
        return ResultadoImportacao(inseridas, substituidas, primeiro_id)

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

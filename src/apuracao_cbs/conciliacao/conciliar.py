"""Conciliação mensal: o que a Receita apurou x o que a contabilidade lançou."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass

from apuracao_cbs.conciliacao.atribuicao import cadastro
from apuracao_cbs.dados.banco import Banco

TEMAS = ("debitos", "creditos", "pagamentos", "recolhimento_rad")
BASES_CREDITO = ("apropriado", "apurado")


@dataclass(frozen=True)
class LinhaConciliacao:
    competencia: str
    tema: str
    api: int  # centavos
    contabilidade: int  # centavos
    diferenca: int  # contabilidade - api
    situacao: str  # confere | diferenca | so_receita | so_contabilidade | informativo


@dataclass(frozen=True)
class LinhaConciliacaoFilial:
    competencia: str
    destino: str  # CNPJ, "sem_cnpj" (lançamento sem CNPJ) ou "sem_atribuicao" (débito sem filial identificável)
    api: int
    contabilidade: int
    diferenca: int
    situacao: str


@dataclass(frozen=True)
class Conciliacao:
    resumo: list[LinhaConciliacao]
    por_filial: list[LinhaConciliacaoFilial]


def _situacao(api_n: int, ct_n: int, diferenca: int, tolerancia: int) -> str:
    if ct_n == 0:
        return "so_receita"
    if api_n == 0:
        return "so_contabilidade"
    return "confere" if abs(diferenca) <= tolerancia else "diferenca"


def _somas(con, sql: str, parametros: tuple) -> dict[str, tuple[int, int]]:
    return {l[0]: (l[1], l[2]) for l in con.execute(sql, parametros)}


def conciliar(
    banco: Banco, raiz: str, tolerancia_centavos: int = 1, base_credito: str = "apropriado"
) -> Conciliacao:
    if base_credito not in BASES_CREDITO:
        raise ValueError(f"Base de crédito inválida: {base_credito}")
    with closing(banco.conectar()) as con:
        api = {
            "debitos": _somas(con, "SELECT competencia, SUM(apurado), COUNT(*) FROM rf_debitos WHERE raiz = ? GROUP BY 1", (raiz,)),
            "creditos": _somas(con, f"SELECT competencia, SUM({base_credito}), COUNT(*) FROM rf_creditos WHERE raiz = ? GROUP BY 1", (raiz,)),
            "pagamentos": _somas(con, "SELECT competencia, SUM(total), COUNT(*) FROM rf_pagamentos WHERE raiz = ? AND tipo = 2 GROUP BY 1", (raiz,)),
            "recolhimento_rad": _somas(con, "SELECT competencia, SUM(total), COUNT(*) FROM rf_pagamentos WHERE raiz = ? AND tipo = 1 GROUP BY 1", (raiz,)),
        }
        contab = {
            tema: _somas(con, "SELECT competencia, SUM(valor), COUNT(*) FROM imp_lancamentos_cbs WHERE raiz = ? AND tipo = ? GROUP BY 1", (raiz, tipo))
            for tema, tipo in (("debitos", "debito"), ("creditos", "credito"), ("pagamentos", "pagamento"))
        }
        contab["recolhimento_rad"] = {}
        resumo: list[LinhaConciliacao] = []
        competencias = sorted({c for d in (*api.values(), *contab.values()) for c in d})
        for competencia in competencias:
            for tema in TEMAS:
                a, a_n = api[tema].get(competencia, (0, 0))
                c, c_n = contab[tema].get(competencia, (0, 0))
                if a_n == 0 and c_n == 0:
                    continue
                if tema == "recolhimento_rad":
                    resumo.append(LinhaConciliacao(competencia, tema, a, 0, 0, "informativo"))
                    continue
                dif = c - a
                resumo.append(LinhaConciliacao(competencia, tema, a, c, dif, _situacao(a_n, c_n, dif, tolerancia_centavos)))
        por_filial = _por_filial(con, banco, raiz, tolerancia_centavos)
    return Conciliacao(resumo, por_filial)


def _por_filial(con, banco: Banco, raiz: str, tolerancia: int) -> list[LinhaConciliacaoFilial]:
    api: dict[tuple[str, str], list[int]] = {}
    for l in con.execute("SELECT competencia, emitente, apurado FROM rf_debitos WHERE raiz = ?", (raiz,)):
        e = l["emitente"]
        destino = e if e and e.startswith(raiz) else "sem_atribuicao"
        s = api.setdefault((l["competencia"], destino), [0, 0])
        s[0] += l["apurado"]
        s[1] += 1
    contab: dict[tuple[str, str], list[int]] = {}
    for l in con.execute(
        "SELECT competencia, cnpj, valor FROM imp_lancamentos_cbs WHERE raiz = ? AND tipo = 'debito'", (raiz,)
    ):
        s = contab.setdefault((l["competencia"], l["cnpj"] or "sem_cnpj"), [0, 0])
        s[0] += l["valor"]
        s[1] += 1
    linhas = []
    for chave in sorted(set(api) | set(contab)):
        competencia, destino = chave
        a, a_n = api.get(chave, [0, 0])
        c, c_n = contab.get(chave, [0, 0])
        dif = c - a
        situacao = "informativo" if destino in ("sem_cnpj", "sem_atribuicao") else _situacao(a_n, c_n, dif, tolerancia)
        linhas.append(LinhaConciliacaoFilial(competencia, destino, a, c, dif, situacao))
    return linhas

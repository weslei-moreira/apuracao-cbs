"""Atribuição dos débitos da Receita às filiais, pelo CNPJ do emitente na chave do documento."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass

from apuracao_cbs.dados.banco import Banco

ORDEM = {"filial": 0, "nao_cadastrada": 1, "outra_raiz": 2, "sem_chave_44": 3}
ROTULOS = {
    "filial": "Filial cadastrada",
    "nao_cadastrada": "CNPJ da raiz que não está no cadastro",
    "outra_raiz": "Emitente de outra raiz",
    "sem_chave_44": "Sem CNPJ identificável na chave (ex.: NFS-e de CPF ou chave ilegível): a filial vem do datamart/contabilidade",
}


@dataclass(frozen=True)
class LinhaFilial:
    competencia: str
    destino: str  # CNPJ do emitente, ou o nome da categoria quando não há CNPJ individual
    categoria: str
    nome: str | None
    apurado: int
    saldo_devedor: int
    extinto: int
    documentos: int


def cadastro(banco: Banco, raiz: str) -> dict[str, str]:
    with closing(banco.conectar()) as con:
        return {l["cnpj"]: l["nome"] for l in con.execute(
            "SELECT cnpj, nome FROM imp_estabelecimentos WHERE raiz = ?", (raiz,))}


def debitos_por_filial(banco: Banco, raiz: str, ambiente: str) -> list[LinhaFilial]:
    """Soma os débitos por competência e emitente. Nada é distribuído às escondidas:
    o que não tem filial identificável fica em categorias próprias, e a soma fecha com o total."""
    conhecidas = cadastro(banco, raiz)
    acumulado: dict[tuple[str, str, str], list[int]] = {}
    with closing(banco.conectar()) as con:
        for l in con.execute(
            "SELECT competencia, emitente, apurado, saldo_devedor, extinto FROM rf_debitos WHERE ambiente = ? AND raiz = ?",
            (ambiente, raiz),
        ):
            emitente = l["emitente"]
            if emitente is None:
                chave = (l["competencia"], "sem_chave_44", "sem_chave_44")
            elif not emitente.startswith(raiz):
                chave = (l["competencia"], "outra_raiz", "outra_raiz")
            elif emitente in conhecidas:
                chave = (l["competencia"], emitente, "filial")
            else:
                chave = (l["competencia"], emitente, "nao_cadastrada")
            soma = acumulado.setdefault(chave, [0, 0, 0, 0])
            soma[0] += l["apurado"]
            soma[1] += l["saldo_devedor"]
            soma[2] += l["extinto"]
            soma[3] += 1
    linhas = [
        LinhaFilial(comp, destino, categoria, conhecidas.get(destino), *valores)
        for (comp, destino, categoria), valores in acumulado.items()
    ]
    return sorted(linhas, key=lambda l: (l.competencia, ORDEM[l.categoria], l.destino))

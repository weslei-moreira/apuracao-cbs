"""Leitura das tabelas importadas para o simulador e armazenamento dos parâmetros."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.simulador.motor import Compra, Entradas, Operacao
from apuracao_cbs.simulador.parametros import Parametros

ARQUIVO_PARAMETROS = "simulador.json"


def carregar_entradas(banco: Banco, raiz: str) -> Entradas:
    with closing(banco.conectar()) as con:
        estabelecimentos = con.execute(
            "SELECT cnpj, nome, vende FROM imp_estabelecimentos WHERE raiz = ?", (raiz,)).fetchall()
        operacoes = tuple(
            Operacao(l["cnpj"], l["competencia"], l["natureza"], l["valor_bruto"], l["desconto"], l["icms"])
            for l in con.execute(
                "SELECT cnpj, competencia, natureza, valor_bruto, desconto, icms FROM imp_operacoes_saida"
                " WHERE raiz = ? ORDER BY id", (raiz,)))
        compras = tuple(
            Compra(l["cnpj"], l["competencia"], l["categoria"], l["valor"], l["fornecedor_regime"])
            for l in con.execute(
                "SELECT cnpj, competencia, categoria, valor, fornecedor_regime FROM imp_compras_creditaveis"
                " WHERE raiz = ? ORDER BY id", (raiz,)))
    return Entradas(
        operacoes, compras,
        frozenset(e["cnpj"] for e in estabelecimentos if e["vende"] == "S"),
        {e["cnpj"]: e["nome"] for e in estabelecimentos},
    )


def carregar_parametros(pasta: Path) -> Parametros:
    """Parâmetros salvos; na falta (ou arquivo corrompido), os valores de exemplo."""
    arquivo = Path(pasta) / ARQUIVO_PARAMETROS
    try:
        return Parametros.de_dict(json.loads(arquivo.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return Parametros.exemplo()


def salvar_parametros(pasta: Path, parametros: Parametros) -> None:
    Path(pasta).mkdir(parents=True, exist_ok=True)
    dados = {**parametros.para_dict(), "eh_exemplo": False}
    (Path(pasta) / ARQUIVO_PARAMETROS).write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")

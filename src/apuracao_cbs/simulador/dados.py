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
            "SELECT cnpj, nome, vende, ativo FROM imp_estabelecimentos WHERE raiz = ?", (raiz,)).fetchall()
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
        frozenset(e["cnpj"] for e in estabelecimentos if e["vende"] == "S" and e["ativo"] != "N"),
        {e["cnpj"]: e["nome"] for e in estabelecimentos},
        inativos=frozenset(e["cnpj"] for e in estabelecimentos if e["ativo"] == "N"),
    )


def ler_parametros(pasta: Path) -> tuple[Parametros, str | None]:
    """Parâmetros salvos e, se o arquivo existir mas estiver ilegível, um aviso (usa o exemplo)."""
    arquivo = Path(pasta) / ARQUIVO_PARAMETROS
    if not arquivo.exists():
        return Parametros.exemplo(), None
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        if not isinstance(dados, dict):
            raise ValueError("não é um objeto")
        return Parametros.de_dict(dados), None
    except (OSError, ValueError, TypeError, AttributeError, ArithmeticError):
        return Parametros.exemplo(), (
            "O arquivo de parâmetros salvos está ilegível; usei os valores de exemplo. Salve os parâmetros de novo.")


def carregar_parametros(pasta: Path) -> Parametros:
    return ler_parametros(pasta)[0]


def salvar_parametros(pasta: Path, parametros: Parametros) -> None:
    Path(pasta).mkdir(parents=True, exist_ok=True)
    dados = {**parametros.para_dict(), "eh_exemplo": False}
    (Path(pasta) / ARQUIVO_PARAMETROS).write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")

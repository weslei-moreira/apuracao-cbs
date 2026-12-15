"""Validação dos arquivos de retorno pelos schemas JSON oficiais da Receita."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources

from jsonschema import Draft202012Validator

APIS: dict[str, str] = {
    "debitos": "debito-retorno",
    "creditos": "credito-retorno",
    "pagamentos": "pagamento-retorno",
    "recolhimentos": "recolhimento-retorno",
    "pcont": "gerar-darf-contrib-retorno",
    "rad": "gerar-darf-ad-retorno",
}


@cache
def carregar_schema(api: str) -> dict:
    if api not in APIS:
        raise ValueError(f"API desconhecida: {api}")
    arquivo = resources.files("apuracao_cbs.rfb").joinpath(
        "dados_schemas", f"{APIS[api]}.schema.json"
    )
    return json.loads(arquivo.read_text(encoding="utf-8"))


def validar_retorno(api: str, conteudo: dict) -> list[str]:
    validador = Draft202012Validator(carregar_schema(api))
    erros = sorted(validador.iter_errors(conteudo), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '(raiz)'}: {e.message}" for e in erros]

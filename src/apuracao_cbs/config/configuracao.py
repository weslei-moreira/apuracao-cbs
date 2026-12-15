"""Configuração não sensível: ambiente da API e CNPJ base."""

from __future__ import annotations

import json
import re
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, field_validator

NOME_ARQUIVO = "configuracao.json"


class Ambiente(StrEnum):
    PRODUCAO_RESTRITA = "prr-apuracao-cbs"
    PRODUCAO = "apuracao-cbs"


class Configuracao(BaseModel):
    ambiente: Ambiente
    cnpj_base: str

    @field_validator("cnpj_base")
    @classmethod
    def _oito_digitos(cls, valor: str) -> str:
        if not re.fullmatch(r"[0-9]{8}", valor):
            raise ValueError("O CNPJ base deve ter exatamente 8 dígitos.")
        return valor

    def url_base(self) -> str:
        return f"https://api.receitafederal.gov.br/{self.ambiente.value}/v2"


def salvar_configuracao(config: Configuracao, pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / NOME_ARQUIVO).write_text(config.model_dump_json(indent=2), encoding="utf-8")


def carregar_configuracao(pasta: Path) -> Configuracao | None:
    arquivo = pasta / NOME_ARQUIVO
    if not arquivo.exists():
        return None
    return Configuracao(**json.loads(arquivo.read_text(encoding="utf-8")))

"""Dados da conexão com o Databricks: endereço e warehouse em arquivo; token ou Secret só no Cofre."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, ValidationError, field_validator

from apuracao_cbs.config.cofre import Credenciais

NOME_ARQUIVO = "databricks.json"
SERVICO_COFRE = "apuracao-cbs-databricks"
ID_TOKEN_PESSOAL = "token-pessoal"  # marca, no Cofre, que o segredo é um token pessoal, e não um Secret
DOMINIOS = (".azuredatabricks.net", ".cloud.databricks.com", ".gcp.databricks.com")


class Origem(BaseModel):
    """Última tabela usada e que coluna dela alimenta cada campo do cadastro."""

    catalogo: str
    tabela: str  # esquema.tabela
    colunas: dict[str, str]


class ConexaoDatabricks(BaseModel):
    host: str
    warehouse_id: str
    origem: Origem | None = None
    explorador: bool = False  # tela avançada, ligada só no computador de quem quiser

    @field_validator("host")
    @classmethod
    def _host(cls, valor: str) -> str:
        """Só domínios do Databricks, sempre por HTTPS: o token nunca vai para outro endereço."""
        valor = valor.strip()
        u = urlparse(valor if "://" in valor else "https://" + valor)
        nome = (u.hostname or "").lower()
        if u.scheme != "https" or u.username or not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]+", nome) or not nome.endswith(DOMINIOS):
            raise ValueError("Endereço do workspace inválido. Use o que aparece no navegador, como "
                             "https://adb-123.4.azuredatabricks.net.")
        return f"https://{nome}"

    @field_validator("warehouse_id")
    @classmethod
    def _warehouse(cls, valor: str) -> str:
        """Aceita o ID ou o “HTTP path” inteiro (/sql/1.0/warehouses/ID)."""
        valor = valor.strip().rstrip("/").rsplit("/", 1)[-1]
        if not re.fullmatch(r"[0-9A-Za-z-]{1,64}", valor):
            raise ValueError("SQL warehouse inválido. Copie o “HTTP path” nos detalhes de conexão do warehouse.")
        return valor


def usa_token_pessoal(credenciais: Credenciais) -> bool:
    return credenciais.client_id == ID_TOKEN_PESSOAL


def salvar_conexao(conexao: ConexaoDatabricks, pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / NOME_ARQUIVO).write_text(conexao.model_dump_json(indent=2), encoding="utf-8")


def carregar_conexao(pasta: Path) -> ConexaoDatabricks | None:
    try:
        return ConexaoDatabricks(**json.loads((pasta / NOME_ARQUIVO).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, ValidationError):
        return None  # ausente ou estragado: a tela pede a conexão de novo


def apagar_conexao(pasta: Path) -> None:
    (pasta / NOME_ARQUIVO).unlink(missing_ok=True)

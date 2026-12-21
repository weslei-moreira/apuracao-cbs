"""Consultas somente leitura ao Databricks (SQL Statement Execution API).

O programa só monta SELECT. Nomes de catálogo, tabela e coluna vão entre crases; valores, como parâmetro.
A exceção é o SQL digitado no explorador, que passa antes por `explorador.so_leitura`.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import httpx

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.databricks.conexao import ConexaoDatabricks, usa_token_pessoal

MAX_LINHAS = 20_000
ESCOPO = "sql:read:restricted-query"  # ID + Secret: token que só consulta


class ErroDatabricks(Exception):
    """Mensagem em português, sem credencial, que pode ir para a tela."""


@dataclass(frozen=True)
class TabelaDatabricks:
    esquema: str
    nome: str

    @property
    def completa(self) -> str:
        return f"{self.esquema}.{self.nome}"


def entre_crases(nome: str) -> str:
    if not nome or len(nome) > 255 or any(ord(c) < 32 for c in nome):
        raise ErroDatabricks("Nome de catálogo, tabela ou coluna inválido.")
    return "`" + nome.replace("`", "``") + "`"


class ClienteDatabricks:
    def __init__(self, conexao: ConexaoDatabricks, credenciais: Credenciais,
                 transporte: httpx.BaseTransport | None = None) -> None:
        self._conexao = conexao
        self._cred = credenciais
        self._transporte = transporte
        self._token: str | None = None
        self._vence_em = 0.0
        self._trava = threading.Lock()  # o explorador consulta em paralelo

    def _enviar(self, caminho: str, **opcoes) -> dict:
        try:
            with httpx.Client(transport=self._transporte, timeout=70.0, follow_redirects=False) as http:
                r = http.post(self._conexao.host + caminho, **opcoes)
        except httpx.HTTPError:
            # A exceção original carrega a requisição (com o token): não propagar.
            raise ErroDatabricks("Não foi possível falar com o Databricks. Confira o endereço e a internet.") from None
        if r.status_code == 400 and caminho.startswith("/oidc/") and "invalid_client" not in r.text:
            raise ErroDatabricks("O Databricks não aceitou o pedido de acesso só de leitura (HTTP 400). "
                                 "Confira o endereço do workspace e se o service principal pode usar SQL.")
        if r.status_code in (400, 401, 403) and caminho.startswith("/oidc/"):
            raise ErroDatabricks("O Databricks recusou o ID e o Secret.")
        if r.status_code == 401:
            raise ErroDatabricks("O Databricks recusou a credencial. O token pode ter vencido: gere outro e salve de novo.")
        if r.status_code == 403:
            raise ErroDatabricks("A credencial não tem permissão para isso no Databricks (HTTP 403). "
                                 "Confira o acesso ao SQL warehouse e o endereço do workspace.")
        if r.status_code == 404:
            raise ErroDatabricks("SQL warehouse não encontrado. Confira o ID na Configuração.")
        if r.status_code != 200:
            raise ErroDatabricks(f"O Databricks não aceitou o pedido (HTTP {r.status_code}).")
        try:
            corpo = r.json()
        except ValueError:
            corpo = None
        if not isinstance(corpo, dict):
            raise ErroDatabricks("O Databricks devolveu uma resposta inesperada.")
        return corpo

    def _obter_token(self) -> str:
        if usa_token_pessoal(self._cred):
            return self._cred.client_secret
        with self._trava:
            return self._token_do_servico()

    def _token_do_servico(self) -> str:
        if self._token is None or time.monotonic() >= self._vence_em:
            corpo = self._enviar(
                "/oidc/v1/token", data={"grant_type": "client_credentials", "scope": ESCOPO},
                auth=httpx.BasicAuth(self._cred.client_id, self._cred.client_secret))
            token = corpo.get("access_token")
            if not isinstance(token, str) or not token:
                raise ErroDatabricks("O Databricks devolveu uma resposta inesperada.")
            validade = corpo.get("expires_in")
            validade = validade if isinstance(validade, (int, float)) and validade > 0 else 3600
            self._token, self._vence_em = token, time.monotonic() + max(validade - 120, 30)
        return self._token

    def consultar(self, sql: str, parametros: dict[str, str] | None = None) -> list[list[str | None]]:
        return self._executar(sql, parametros)[1]

    def consultar_com_colunas(self, sql: str) -> tuple[list[tuple[str, str]], list[list[str | None]]]:
        """Também devolve (nome, tipo) de cada coluna, para quando o programa não sabe o que o SELECT traz."""
        manifesto, linhas = self._executar(sql, None)
        colunas = (manifesto.get("schema") or {}).get("columns") or []
        return [(str(c.get("name") or ""), str(c.get("type_name") or "")) for c in colunas], linhas

    def _executar(self, sql: str, parametros: dict[str, str] | None) -> tuple[dict, list[list[str | None]]]:
        corpo = self._enviar(
            "/api/2.0/sql/statements",
            headers={"Authorization": f"Bearer {self._obter_token()}"},
            json={
                "warehouse_id": self._conexao.warehouse_id, "statement": sql,
                "disposition": "INLINE", "format": "JSON_ARRAY", "row_limit": MAX_LINHAS,
                "wait_timeout": "50s", "on_wait_timeout": "CANCEL",
                "parameters": [{"name": k, "value": v} for k, v in (parametros or {}).items()],
            })
        situacao = corpo.get("status") or {}
        if situacao.get("state") == "CANCELED":
            raise ErroDatabricks("A consulta passou de 50 segundos. O SQL warehouse pode estar ligando (espere um ou dois "
                                 "minutos e tente de novo) ou a tabela é pesada demais para essa consulta.")
        if situacao.get("state") != "SUCCEEDED":
            detalhe = str((situacao.get("error") or {}).get("message") or "")[:600]
            raise ErroDatabricks(f"O Databricks não concluiu a consulta. {detalhe}".strip())
        resultado = corpo.get("result") or {}
        manifesto = corpo.get("manifest") or {}
        if manifesto.get("truncated") or resultado.get("next_chunk_internal_link"):
            raise ErroDatabricks("O resultado é grande demais. Escolha uma tabela mais específica ou menos colunas.")
        return manifesto, resultado.get("data_array") or []

    # ---- o que existe para escolher ------------------------------------------------------
    def testar(self) -> None:
        self.consultar("SELECT 1")

    def catalogos(self) -> list[str]:
        """Só aparecem os catálogos a que a credencial tem acesso."""
        return [l[0] for l in self.consultar(
            "SELECT catalog_name FROM system.information_schema.catalogs ORDER BY 1") if l[0]]

    def tabelas(self, catalogo: str) -> list[TabelaDatabricks]:
        return [TabelaDatabricks(l[0], l[1]) for l in self.consultar(
            f"SELECT table_schema, table_name FROM {entre_crases(catalogo)}.information_schema.tables "
            "WHERE table_schema <> 'information_schema' ORDER BY 1, 2") if l[0] and l[1]]

    def colunas(self, catalogo: str, esquema: str, tabela: str) -> list[str]:
        return [l[0] for l in self.consultar(
            f"SELECT column_name FROM {entre_crases(catalogo)}.information_schema.columns "
            "WHERE table_schema = :esquema AND table_name = :tabela ORDER BY ordinal_position",
            {"esquema": esquema, "tabela": tabela}) if l[0]]

"""Token OAuth2 (client_credentials) com cache e limite de 2 emissões por hora."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable

import httpx

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.rfb.erros import (
    CredenciaisAusentes,
    CredenciaisRecusadas,
    ErroApuracao,
    LimiteToken,
    RespostaInesperada,
)

URL_TOKEN = "https://api.receitafederal.gov.br/token"
VALIDADE_PADRAO = 3600  # segundos; Receita Integra, Documentação Técnica v1.4
FOLGA = 300  # renova 5 min antes de vencer
JANELA = 3600
MAX_EMISSOES_NA_JANELA = 2


class GerenteToken:
    def __init__(
        self,
        credenciais: Credenciais,
        transporte: httpx.BaseTransport | None = None,
        relogio: Callable[[], float] = time.time,
    ) -> None:
        self._cred = credenciais
        self._http = httpx.Client(transport=transporte, timeout=30.0)
        self._relogio = relogio
        self._token: str | None = None
        self._vence_em = 0.0
        self._emissoes: list[float] = []
        self._trava = threading.Lock()
        self._modo: str | None = None  # "basic" ou "corpo", descoberto na primeira emissão

    @property
    def modo(self) -> str | None:
        """Como o Secret foi aceito: \"basic\" ou \"corpo\"; None enquanto não descoberto."""
        return self._modo

    def obter(self, forcar: bool = False) -> str:
        with self._trava:
            return self._obter(forcar)

    def _obter(self, forcar: bool) -> str:
        if not self._cred.client_id.strip() or not self._cred.client_secret.strip():
            raise CredenciaisAusentes("Informe o ID e o Secret da credencial da Receita.")
        agora = self._relogio()
        if not forcar and self._token and agora < self._vence_em - FOLGA:
            return self._token
        self._emissoes = [t for t in self._emissoes if agora - t < JANELA]
        if len(self._emissoes) >= MAX_EMISSOES_NA_JANELA:
            raise LimiteToken(
                "A Receita permite 2 tokens por hora. Aguarde antes de pedir outro."
            )
        # Cada chamada que chega à rede conta, mesmo se falhar: evita martelar a Receita.
        self._emissoes.append(agora)
        self._emitir()
        return self._token  # type: ignore[return-value]

    # ------------------------------------------------------------------
    def _emitir(self) -> None:
        modos = [self._modo] if self._modo else ["basic", "corpo"]
        resposta = None
        for modo in modos:
            resposta = self._pedir(modo)
            if resposta.status_code == 200:
                self._modo = modo
                break
            if not self._recusa_de_cliente(resposta):
                break
        assert resposta is not None
        if resposta.status_code == 429:
            raise LimiteToken("A Receita recusou o pedido de token por excesso de chamadas.")
        if resposta.status_code != 200:
            if self._recusa_de_cliente(resposta):
                raise CredenciaisRecusadas("A Receita recusou o ID e o Secret informados.")
            raise RespostaInesperada(f"Resposta inesperada do servidor de token (HTTP {resposta.status_code}).")
        try:
            corpo = resposta.json()
            token = corpo["access_token"]
        except (ValueError, KeyError, TypeError):
            raise RespostaInesperada("A resposta do token não trouxe access_token.") from None
        try:
            validade = float(corpo.get("expires_in", VALIDADE_PADRAO))
        except (TypeError, ValueError):
            validade = VALIDADE_PADRAO
        if not math.isfinite(validade):
            validade = VALIDADE_PADRAO
        validade = max(validade, FOLGA + 60)  # piso: evita pedir token novo a cada chamada
        self._token = token
        self._vence_em = self._relogio() + validade

    def _pedir(self, modo: str) -> httpx.Response:
        dados = {"grant_type": "client_credentials"}
        auth = None
        if modo == "basic":
            auth = httpx.BasicAuth(self._cred.client_id, self._cred.client_secret)
        else:
            dados.update(client_id=self._cred.client_id, client_secret=self._cred.client_secret)
        try:
            return self._http.post(URL_TOKEN, data=dados, auth=auth)
        except httpx.HTTPError:
            # A exceção original carrega a requisição (com o Secret): não propagar.
            raise ErroApuracao(
                "Falha de comunicação com a Receita. Verifique a internet e tente de novo."
            ) from None

    @staticmethod
    def _recusa_de_cliente(resposta: httpx.Response) -> bool:
        if resposta.status_code == 401:
            return True
        if resposta.status_code != 400:
            return False
        try:
            return resposta.json().get("error") in ("invalid_client", "unauthorized_client")
        except (ValueError, AttributeError):
            return False

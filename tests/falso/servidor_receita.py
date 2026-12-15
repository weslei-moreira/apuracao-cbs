"""Servidor falso da Receita (token, consultas assíncronas, situação, download).

Imita só o contrato documentado, sem rede. Usado pelos testes por meio de
httpx.MockTransport. Nenhuma credencial real é usada.
"""

from __future__ import annotations

import base64
import json
import re
import threading
from typing import Literal
from urllib.parse import parse_qs

import httpx

APIS_CONSULTA = {"debitos", "creditos", "pagamentos", "recolhimentos", "pcont", "rad"}
ROTA = re.compile(
    r"^/(?P<amb>prr-apuracao-cbs|apuracao-cbs)/v2/(?P<api>[a-z]+)/(?P<arg>[^/]+)$"
)


def _json(status: int, corpo: dict) -> httpx.Response:
    return httpx.Response(status, json=corpo)


class ReceitaFalsa:
    def __init__(
        self,
        client_id: str = "id-teste",
        client_secret: str = "segredo-teste",
        modo_auth: Literal["basic", "corpo"] = "basic",
        limite_diario: int = 4,
        expires_in: int = 3600,
    ) -> None:
        self.expires_in = expires_in
        self.client_id_valido = client_id
        self.client_secret_valido = client_secret
        self.modo_auth = modo_auth
        self.limite_diario = limite_diario
        self.tokens_emitidos = 0
        self.consultas_por_api: dict[str, int] = {}
        self.situacoes: dict[str, str] = {}
        self.arquivos: dict[str, dict] = {}
        self.arquivos_brutos: dict[str, bytes] = {}
        self._trava = threading.Lock()
        self.requisicoes: list[httpx.Request] = []
        self.corpos: list[tuple[str, dict]] = []
        self._tokens: set[str] = set()
        self._sequencia = 0

    def transporte(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._tratar)

    def concluir(self, tiquete: str, arquivo: dict) -> None:
        self.situacoes[tiquete] = "CONCLUIDA"
        self.arquivos[tiquete] = arquivo

    # ---- roteamento -------------------------------------------------
    def _tratar(self, req: httpx.Request) -> httpx.Response:
        self.requisicoes.append(req)
        host, caminho = req.url.host, req.url.path
        if host == "storage.falso" and caminho.startswith("/arquivo/"):
            return self._arquivo(req, caminho.rsplit("/", 1)[-1])
        if host != "api.receitafederal.gov.br":
            return _json(404, {"codigoErro": "NAO_ENCONTRADO"})
        if caminho == "/token" and req.method == "POST":
            return self._token(req)
        m = ROTA.match(caminho)
        if not m:
            return _json(404, {"codigoErro": "NAO_ENCONTRADO"})
        if not self._bearer_valido(req):
            return _json(401, {"codigoErro": "NAO_AUTORIZADO", "mensagemErro": "consumidor inválido"})
        api, arg = m["api"], m["arg"]
        if req.method == "POST" and api in APIS_CONSULTA:
            return self._abrir(api, arg, req)
        if req.method == "GET" and api == "situacao":
            return self._situacao(arg)
        if req.method == "GET" and api == "download":
            return self._download(req, m["amb"], arg)
        return _json(404, {"codigoErro": "NAO_ENCONTRADO"})

    # ---- handlers ---------------------------------------------------
    def _token(self, req: httpx.Request) -> httpx.Response:
        corpo = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        if corpo.get("grant_type") != "client_credentials":
            return _json(400, {"error": "unsupported_grant_type"})
        cid = segredo = None
        if self.modo_auth == "basic":
            auth = req.headers.get("authorization", "")
            if auth.startswith("Basic "):
                bruto = base64.b64decode(auth[6:]).decode()
                cid, _, segredo = bruto.partition(":")
        else:
            cid, segredo = corpo.get("client_id"), corpo.get("client_secret")
        if (cid, segredo) != (self.client_id_valido, self.client_secret_valido):
            return _json(
                400,
                {"error": "invalid_client", "error_description": "Invalid client authentication"},
            )
        with self._trava:
            self.tokens_emitidos += 1
            token = f"tok-{self.tokens_emitidos}"
        self._tokens.add(token)
        return _json(200, {"access_token": token, "token_type": "Bearer", "expires_in": self.expires_in})

    def _bearer_valido(self, req: httpx.Request) -> bool:
        auth = req.headers.get("authorization", "")
        return auth.startswith("Bearer ") and auth[7:] in self._tokens

    def _abrir(self, api: str, cnpj: str, req: httpx.Request) -> httpx.Response:
        try:
            corpo = json.loads(req.content or b"{}")
        except ValueError:
            corpo = None
        if api == "pcont" and not (isinstance(corpo, dict) and corpo.get("pa") and corpo.get("opcaoPagamento")):
            return _json(400, {"codigoErro": "REQUISICAO_INVALIDA", "mensagemErro": "corpo da requisição inválido"})
        if api == "rad" and not (isinstance(corpo, dict) and isinstance(corpo.get("chaveDFE"), list) and corpo.get("opcaoPagamento")):
            return _json(400, {"codigoErro": "REQUISICAO_INVALIDA", "mensagemErro": "corpo da requisição inválido"})
        with self._trava:
            self.corpos.append((api, corpo if isinstance(corpo, dict) else {}))
            return self._abrir_travado(api, cnpj)

    def _abrir_travado(self, api: str, cnpj: str) -> httpx.Response:
        if len(cnpj) != 8 or not cnpj.isdigit():
            return _json(400, {"codigoErro": "CNPJ_INVALIDO", "mensagemErro": "CNPJ base deve ter 8 dígitos"})
        self.consultas_por_api[api] = self.consultas_por_api.get(api, 0) + 1
        if api in {"debitos", "creditos", "pagamentos", "recolhimentos"} and (
            self.consultas_por_api[api] > self.limite_diario
        ):
            return _json(429, {"codigoErro": "LIMITE_EXCEDIDO", "mensagemErro": "Cota diária excedida"})
        self._sequencia += 1
        tiquete = f"TQ-{self._sequencia:08d}"
        self.situacoes[tiquete] = "PENDENTE"
        return _json(201, {"tiqueteSolicitacao": tiquete, "tEASegundos": -1})

    def _situacao(self, tiquete: str) -> httpx.Response:
        situacao = self.situacoes.get(tiquete)
        if situacao is None:
            return _json(404, {"situacao": "ERRO", "codigoErro": "NAO_ENCONTRADO", "mensagemErro": "tíquete desconhecido"})
        corpo = {"situacao": situacao}
        if situacao in {"ERRO", "EXPIRADA"}:
            corpo.update(codigoErro=situacao, mensagemErro="Falha simulada")
        return _json(200, corpo)

    def _download(self, req: httpx.Request, amb: str, tiquete: str) -> httpx.Response:
        if self.situacoes.get(tiquete) != "CONCLUIDA":
            return _json(404, {"codigoErro": "ARQUIVO_INDISPONIVEL", "mensagemErro": "Arquivo de retorno indisponível"})
        return _json(
            200,
            {
                "urlAssinada": f"https://storage.falso/arquivo/{tiquete}?X-Amz-Signature=segredo-temporario",
                "urlAssinadaExpiraEm": "2026-12-17T14:30:00Z",
            },
        )

    def _arquivo(self, req: httpx.Request, tiquete: str) -> httpx.Response:
        if "authorization" in req.headers:
            return _json(400, {"codigoErro": "AUTHORIZATION_NAO_PERMITIDO"})
        if tiquete in self.arquivos_brutos:
            return httpx.Response(200, content=self.arquivos_brutos[tiquete], headers={"content-type": "application/json"})
        if tiquete not in self.arquivos:
            return _json(404, {"codigoErro": "ARQUIVO_INDISPONIVEL"})
        return _json(200, self.arquivos[tiquete])

"""Cliente das APIs assíncronas da Apuração Assistida da CBS."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

import httpx

from apuracao_cbs.config.configuracao import Configuracao
from apuracao_cbs.rfb.erros import (
    ArquivoIndisponivel,
    CotaExcedida,
    CredenciaisRecusadas,
    ErroApuracao,
    RecusaDefinitiva,
    RespostaInesperada,
)
from apuracao_cbs.rfb.token import GerenteToken

# O httpx registra a URL completa em INFO, inclusive a urlAssinada (segredo temporário).
for _nome in ("httpx", "httpcore"):
    logging.getLogger(_nome).setLevel(logging.WARNING)

LIMITE_BYTES = 100 * 1024 * 1024  # arquivo maior que isto é recusado

ApiConsulta = Literal["debitos", "creditos", "pagamentos", "recolhimentos"]


class Situacao(StrEnum):
    PENDENTE = "PENDENTE"
    EM_PROCESSAMENTO = "EM_PROCESSAMENTO"
    CONCLUIDA = "CONCLUIDA"
    ERRO = "ERRO"
    EXPIRADA = "EXPIRADA"


@dataclass(frozen=True)
class SituacaoResultado:
    situacao: Situacao
    codigo_erro: str | None = None
    mensagem_erro: str | None = None


@dataclass(frozen=True)
class LinkDownload:
    url_assinada: str = field(repr=False)
    expira_em: str | None = None


class ClienteReceita:
    def __init__(
        self,
        config: Configuracao,
        token: GerenteToken,
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        self._token = token
        self._http = httpx.Client(transport=transporte, timeout=60.0)

    def testar_conexao(self) -> str | None:
        """Pede só o token; devolve como o Secret foi aceito (\"basic\" ou \"corpo\")."""
        self._token.obter()
        return self._token.modo

    def abrir_consulta(self, api: ApiConsulta) -> str:
        return self._abrir(api, {"urlRetorno": ""})

    def abrir_darf(self, api: Literal["pcont", "rad"], corpo: dict) -> str:
        """Pede a geração do DARF (PCONT ou RAD); o corpo vem validado de darf.modelos."""
        return self._abrir(
            api, corpo,
            "A Receita recusou o pedido por excesso de chamadas. Aguarde um pouco e tente de novo.",
        )

    def _abrir(self, api: str, corpo: dict, msg_429: str | None = None) -> str:
        url = f"{self._config.url_base()}/{api}/{self._config.cnpj_base}"
        resposta = self._enviar("POST", url, headers=self._autorizacao(), json=corpo)
        self._conferir(resposta, msg_429)
        return self._campo(resposta, "tiqueteSolicitacao")

    def situacao(self, tiquete: str) -> SituacaoResultado:
        resposta = self._enviar(
            "GET", f"{self._config.url_base()}/situacao/{tiquete}", headers=self._autorizacao()
        )
        self._conferir(resposta)
        corpo = self._json(resposta)
        try:
            situacao = Situacao(corpo["situacao"])
        except (KeyError, ValueError):
            raise RespostaInesperada("Situação desconhecida na resposta da Receita.") from None
        return SituacaoResultado(situacao, corpo.get("codigoErro"), corpo.get("mensagemErro"))

    def link_download(self, tiquete: str) -> LinkDownload:
        resposta = self._enviar(
            "GET", f"{self._config.url_base()}/download/{tiquete}", headers=self._autorizacao()
        )
        if resposta.status_code == 404:
            raise ArquivoIndisponivel("O arquivo de retorno ainda não está disponível ou já expirou.")
        self._conferir(resposta)
        corpo = self._json(resposta)
        return LinkDownload(self._campo(resposta, "urlAssinada"), corpo.get("urlAssinadaExpiraEm"))

    def baixar_bruto(self, link: LinkDownload, limite: int = LIMITE_BYTES) -> bytes:
        """GET direto na URL assinada (sem Authorization), devolvendo os bytes como vieram."""
        try:
            with self._http.stream("GET", link.url_assinada) as resposta:
                if resposta.status_code in (403, 404):
                    raise ArquivoIndisponivel("O arquivo de retorno expirou ou não está mais disponível.")
                if resposta.status_code != 200:
                    raise RespostaInesperada(f"Falha ao baixar o arquivo (HTTP {resposta.status_code}).")
                partes: list[bytes] = []
                total = 0
                for pedaco in resposta.iter_bytes():
                    total += len(pedaco)
                    if total > limite:
                        raise RespostaInesperada("O arquivo de retorno é maior que o limite aceito.")
                    partes.append(pedaco)
                return b"".join(partes)
        except httpx.HTTPError:
            # A mensagem original pode conter a URL assinada: não propagar.
            raise ErroApuracao("Falha de comunicação com a Receita. Verifique a internet e tente de novo.") from None

    def baixar_arquivo(self, link: LinkDownload) -> dict:
        try:
            corpo = json.loads(self.baixar_bruto(link))
        except ValueError:
            raise RespostaInesperada("A Receita devolveu um arquivo que não é JSON.") from None
        if not isinstance(corpo, dict):
            raise RespostaInesperada("A Receita devolveu um JSON em formato inesperado.")
        return corpo

    # ------------------------------------------------------------------
    def _enviar(self, metodo: str, url: str, **opcoes) -> httpx.Response:
        try:
            return self._http.request(metodo, url, **opcoes)
        except httpx.HTTPError:
            # A mensagem original pode conter a URL assinada: não propagar.
            raise ErroApuracao("Falha de comunicação com a Receita. Verifique a internet e tente de novo.") from None

    def _autorizacao(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token.obter()}"}

    @staticmethod
    def _conferir(resposta: httpx.Response, msg_429: str | None = None) -> None:
        codigo = resposta.status_code
        if codigo in (200, 201):
            return
        if codigo == 401:
            raise CredenciaisRecusadas("A Receita recusou o token ou a credencial.")
        if codigo == 429:
            raise CotaExcedida(msg_429 or "Limite de consultas da Receita atingido (4 por dia, por API).")
        codigo_erro = None
        try:
            detalhe = resposta.json()
            codigo_erro = detalhe.get("codigoErro") if isinstance(detalhe.get("codigoErro"), str) else None
            texto = f"{detalhe.get('codigoErro', '')}: {detalhe.get('mensagemErro', '')}".strip(": ")
        except (ValueError, AttributeError):
            texto = ""
        mensagem = f"Erro da Receita (HTTP {codigo}). {texto}".strip()
        if 400 <= codigo < 500 and codigo != 408:
            raise RecusaDefinitiva(mensagem, codigo_erro)
        raise RespostaInesperada(mensagem)

    @staticmethod
    def _json(resposta: httpx.Response) -> dict:
        try:
            corpo = resposta.json()
        except ValueError:
            raise RespostaInesperada("A Receita devolveu uma resposta que não é JSON.") from None
        if not isinstance(corpo, dict):
            raise RespostaInesperada("A Receita devolveu um JSON em formato inesperado.")
        return corpo

    def _campo(self, resposta: httpx.Response, nome: str) -> str:
        valor = self._json(resposta).get(nome)
        if not isinstance(valor, str) or not valor:
            raise RespostaInesperada(f"A resposta da Receita não trouxe {nome}.")
        return valor

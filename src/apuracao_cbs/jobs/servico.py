"""Orquestra as consultas assíncronas: abrir, acompanhar, baixar, validar e guardar."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from apuracao_cbs.config.configuracao import Configuracao
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes, Solicitacao, dia_de
from apuracao_cbs.rfb.cliente import ClienteReceita, Situacao
from apuracao_cbs.rfb.erros import ArquivoIndisponivel, CotaExcedida
from apuracao_cbs.rfb.schemas import validar_retorno

LIMITE_DIARIO = 4
DIAS_DE_ROTINA = 7
APIS_DE_CONSULTA = ("debitos", "creditos", "pagamentos", "recolhimentos")
MAX_AVISOS = 5


@dataclass(frozen=True)
class Cota:
    usadas: int
    limite: int
    restantes: int
    esgotada: bool


class ServicoConsultas:
    def __init__(
        self,
        config: Configuracao,
        cliente: ClienteReceita,
        repo: RepositorioSolicitacoes,
        armazem: ArmazemArquivos,
        relogio: Callable[[], datetime],
    ) -> None:
        self._config = config
        self._cliente = cliente
        self._repo = repo
        self._armazem = armazem
        self._relogio = relogio

    @property
    def _chave(self) -> tuple[str, str]:
        return self._config.ambiente.value, self._config.cnpj_base

    def cota(self, api: str) -> Cota:
        ambiente, cnpj = self._chave
        dia = dia_de(self._relogio())
        usadas = self._repo.contar_do_dia(api, ambiente, cnpj, dia)
        esgotada = self._repo.esta_esgotada(api, ambiente, cnpj, dia)
        restantes = 0 if esgotada else max(0, LIMITE_DIARIO - usadas)
        return Cota(usadas, LIMITE_DIARIO, restantes, esgotada)

    def abrir(self, api: str) -> Solicitacao:
        ambiente, cnpj = self._chave
        if self.cota(api).restantes == 0:
            raise CotaExcedida("A cota de hoje desta consulta acabou. Ela zera à meia-noite.")
        try:
            tiquete = self._cliente.abrir_consulta(api)  # type: ignore[arg-type]
        except CotaExcedida:
            self._repo.marcar_esgotada(api, ambiente, cnpj, dia_de(self._relogio()))
            raise
        return self._repo.criar(api, ambiente, cnpj, tiquete, self._relogio())

    def atualizar(self, id: int) -> Solicitacao:
        solicitacao = self._repo.obter(id)
        if solicitacao is None:
            raise LookupError(f"Solicitação {id} não encontrada.")
        if self._encerrada(solicitacao):
            return solicitacao
        resultado = self._cliente.situacao(solicitacao.tiquete)
        solicitacao = self._repo.atualizar(
            id,
            situacao=resultado.situacao.value,
            codigo_erro=resultado.codigo_erro,
            mensagem_erro=resultado.mensagem_erro,
        )
        if resultado.situacao is Situacao.CONCLUIDA:
            solicitacao = self._baixar(solicitacao)
        return solicitacao

    def atualizar_pendentes(self) -> list[Solicitacao]:
        ambiente, cnpj = self._chave
        return [self.atualizar(s.id) for s in self._repo.pendentes(ambiente, cnpj)]

    def recentes(self, limite: int = 50) -> list[Solicitacao]:
        ambiente, cnpj = self._chave
        return self._repo.listar(ambiente, cnpj, limite=limite)

    def avisos_de_rotina(self) -> dict[str, int | None]:
        ambiente, cnpj = self._chave
        agora = self._relogio()
        atrasadas: dict[str, int | None] = {}
        for api in APIS_DE_CONSULTA:
            ultima = self._repo.ultima_concluida(api, ambiente, cnpj)
            if ultima is None:
                atrasadas[api] = None
            elif (dias := (agora - ultima).days) > DIAS_DE_ROTINA:
                atrasadas[api] = dias
        return atrasadas

    # ------------------------------------------------------------------
    @staticmethod
    def _encerrada(s: Solicitacao) -> bool:
        if s.situacao in ("ERRO", "EXPIRADA"):
            return True
        if s.situacao == "CONCLUIDA":
            return s.arquivo is not None or "arquivo_expirado" in (s.avisos or "")
        return False

    def _baixar(self, s: Solicitacao) -> Solicitacao:
        try:
            link = self._cliente.link_download(s.tiquete)
            conteudo = self._cliente.baixar_arquivo(link)
        except ArquivoIndisponivel:
            return self._repo.atualizar(
                s.id, avisos="arquivo_expirado: o link de download venceu (48 h); abra nova consulta."
            )
        caminho = self._armazem.gravar(s.api, s.tiquete, conteudo)
        erros = validar_retorno(s.api, conteudo)
        avisos = "\n".join(erros[:MAX_AVISOS]) if erros else None
        return self._repo.atualizar(s.id, arquivo=caminho, baixada_em=self._relogio(), avisos=avisos)

"""Orquestra as consultas assíncronas: abrir, acompanhar, baixar, validar e guardar."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from apuracao_cbs.config.configuracao import Configuracao
from apuracao_cbs.darf.modelos import PedidoPcont, PedidoRad, ResultadoDarf, ler_resultado
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes, Solicitacao, dia_de
from apuracao_cbs.recebido.ingestao import ArquivoDeOutraRaiz, Recebido, ResultadoIngestao, TABELAS
from apuracao_cbs.rfb.cliente import ClienteReceita, Situacao
from apuracao_cbs.rfb.erros import (
    ArquivoIndisponivel,
    CotaExcedida,
    CredenciaisAusentes,
    CredenciaisRecusadas,
    ErroApuracao,
    LimiteToken,
    RecusaDefinitiva,
)
from apuracao_cbs.rfb.schemas import validar_retorno

LIMITE_DIARIO = 4
DIAS_DE_ROTINA = 7
APIS_DE_CONSULTA = ("debitos", "creditos", "pagamentos", "recolhimentos")
LIMITE_DARF = 10_000  # DARF não tem cota diária; o valor só satisfaz a reserva
MAX_AVISOS = 5
TAMANHO_AVISO = 200
AVISO_INCERTA = (
    "A Receita pode ter aceitado esta consulta, mas a resposta não chegou. "
    "Confira no portal antes de tentar de novo; a vaga de hoje continua contada."
)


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
        recebido: Recebido | None = None,
    ) -> None:
        self._recebido = recebido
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
        agora = self._relogio()
        # A vaga é reservada de forma atômica ANTES de falar com a Receita: duas
        # requisições simultâneas nunca gastam mais que o limite do dia.
        reserva = self._repo.reservar(api, ambiente, cnpj, agora, LIMITE_DIARIO)
        if reserva is None:
            raise CotaExcedida("A cota de hoje desta consulta acabou. Ela zera à meia-noite.")
        return self._enviar_reservado(
            reserva, lambda: self._cliente.abrir_consulta(api), esgota_cota_no_429=True  # type: ignore[arg-type]
        )

    def abrir_darf(self, pedido: PedidoPcont | PedidoRad) -> Solicitacao:
        """Pede o DARF à Receita. Não tem cota diária, mas recusa pedido idêntico em andamento."""
        ambiente, cnpj = self._chave
        api = "pcont" if isinstance(pedido, PedidoPcont) else "rad"
        reserva = self._repo.reservar(
            api, ambiente, cnpj, self._relogio(), LIMITE_DARF,
            parametros=pedido.parametros(), unico_por_parametros=True,
        )
        if reserva is None:  # inalcançável com LIMITE_DARF, mas nunca seguir sem reserva
            raise CotaExcedida("Muitos pedidos de DARF hoje.")
        return self._enviar_reservado(
            reserva, lambda: self._cliente.abrir_darf(api, pedido.corpo()), esgota_cota_no_429=False
        )

    def _enviar_reservado(self, reserva: Solicitacao, chamada, esgota_cota_no_429: bool) -> Solicitacao:
        ambiente, cnpj = self._chave
        try:
            # O token é obtido ANTES do envio: se ele falhar, a Receita não viu o pedido.
            self._cliente.testar_conexao()
        except BaseException:
            self._repo.liberar(reserva.id)
            raise
        try:
            tiquete = chamada()
        except CotaExcedida:
            self._repo.liberar(reserva.id)
            if esgota_cota_no_429:
                self._repo.marcar_esgotada(reserva.api, ambiente, cnpj, dia_de(reserva.aberta_em))
            raise
        except (CredenciaisAusentes, CredenciaisRecusadas, LimiteToken, RecusaDefinitiva):
            self._repo.liberar(reserva.id)  # a Receita recusou: nada foi gerado
            raise
        except BaseException:
            self._repo.marcar_incerta(reserva.id, AVISO_INCERTA)
            raise
        return self._repo.confirmar_reserva(reserva.id, tiquete)

    def descartar(self, id: int) -> Solicitacao | None:
        """Libera um pedido de resultado incerto depois de o usuário conferir no portal."""
        if self.obter(id) is None:
            return None
        return self._repo.descartar(id)

    def resultado_darf(self, id: int) -> ResultadoDarf | None:
        solicitacao = self.obter(id)
        if solicitacao is None or solicitacao.api not in ("pcont", "rad") or not solicitacao.arquivo:
            return None
        try:
            conteudo = self._armazem.ler(solicitacao.arquivo)
        except (ValueError, OSError):
            return None
        return ler_resultado(conteudo) if isinstance(conteudo, dict) else None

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

    def pendentes(self) -> list[Solicitacao]:
        ambiente, cnpj = self._chave
        return self._repo.pendentes(ambiente, cnpj)

    def obter(self, id: int) -> Solicitacao | None:
        solicitacao = self._repo.obter(id)
        if solicitacao and (solicitacao.ambiente, solicitacao.cnpj_base) == self._chave:
            return solicitacao
        return None

    def atualizar_pendentes(self) -> list[Solicitacao]:
        """Atualiza todas as pendentes; a falha de uma não impede as outras."""
        resultado = []
        for pendente in self.pendentes():
            try:
                resultado.append(self.atualizar(pendente.id))
            except (ErroApuracao, ValueError, OSError):
                resultado.append(
                    self._repo.atualizar(
                        pendente.id, avisos="Falha ao consultar ou baixar; nova tentativa na próxima atualização."
                    )
                )
        return resultado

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
        if s.situacao in ("ERRO", "EXPIRADA", "RESERVADA", "INCERTA"):
            return True
        if s.situacao == "CONCLUIDA":
            return s.arquivo is not None or "arquivo_expirado" in (s.avisos or "")
        return False

    def _baixar(self, s: Solicitacao) -> Solicitacao:
        try:
            link = self._cliente.link_download(s.tiquete)
            bruto = self._cliente.baixar_bruto(link)
        except ArquivoIndisponivel:
            return self._repo.atualizar(
                s.id, avisos="arquivo_expirado: o link de download venceu (48 h); abra nova consulta."
            )
        caminho = self._armazem.gravar_bruto(s.api, s.tiquete, bruto)
        erros = self._validar(s.api, bruto)
        avisos = "\n".join(e[:TAMANHO_AVISO] for e in erros[:MAX_AVISOS]) if erros else None
        aviso_ingestao = self._ingerir(s.api, bruto)
        if aviso_ingestao:
            avisos = f"{avisos}\n{aviso_ingestao}" if avisos else aviso_ingestao
        return self._repo.atualizar(s.id, arquivo=caminho, baixada_em=self._relogio(), avisos=avisos)

    def _ingerir(self, api: str, bruto: bytes) -> str | None:
        """Alimenta as tabelas normalizadas; falha aqui nunca perde o arquivo baixado."""
        if self._recebido is None or api not in TABELAS:
            return None
        try:
            conteudo = json.loads(bruto)
            if not isinstance(conteudo, dict):
                return None
            resultado = self._recebido.ingerir(api, self._config.cnpj_base, conteudo)
            if resultado.ignorados:
                return f"{resultado.ignorados} item(ns) do arquivo não puderam ser lidos e ficaram fora da conciliação."
        except ArquivoDeOutraRaiz:
            return "O arquivo não é da raiz de CNPJ configurada e não foi usado na conciliação."
        except Exception:
            return "Não foi possível processar o arquivo para a conciliação; use Reprocessar."
        return None

    def reprocessar(self) -> ResultadoIngestao:
        """Refaz as tabelas normalizadas a partir dos arquivos guardados (do mais antigo ao mais novo),
        numa única transação, apagando antes o que havia para esta raiz e ambiente."""
        if self._recebido is None:
            return ResultadoIngestao(0, 0, 0)
        ambiente, cnpj = self._chave

        def arquivos():
            for s in reversed(self._repo.listar(ambiente, cnpj, limite=100_000)):
                if s.api in TABELAS and s.situacao == "CONCLUIDA" and s.arquivo:
                    try:
                        yield s.api, self._armazem.ler(s.arquivo)
                    except (ValueError, OSError):
                        yield s.api, None  # arquivo ilegível: vira 'falha', não erro 500

        return self._recebido.reconstruir(cnpj, arquivos())

    @staticmethod
    def _validar(api: str, bruto: bytes) -> list[str]:
        try:
            conteudo = json.loads(bruto)
        except ValueError:
            return ["O arquivo não é um JSON válido."]
        if not isinstance(conteudo, dict):
            return ["O arquivo não é um objeto JSON."]
        return validar_retorno(api, conteudo)

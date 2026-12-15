"""Pedidos e resultados dos DARF da CBS: PCONT (contribuinte) e RAD (adquirente)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum

PA_VALIDO = re.compile(r"(0[1-9]|1[0-2])/[0-9]{4}")
CHAVE_VALIDA = re.compile(r"[0-9]{44}")
MAX_CHAVES = 99
MAX_DIGITOS = 18  # Number (18,2)
ANO_INICIAL = 2026  # a CBS começa a ser apurada em 2026


class Opcao(StrEnum):
    TOTAL = "PAGAMENTO_TOTAL"
    PARCIAL = "PAGAMENTO_PARCIAL"


def _dinheiro(valor: object) -> Decimal:
    try:
        d = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError):
        raise ValueError("O valor deve ser um número, como 1500.75.") from None
    if not d.is_finite() or d <= 0:
        raise ValueError("O valor deve ser maior que zero.")
    if d.as_tuple().exponent < -2:
        raise ValueError("O valor deve ter no máximo 2 casas decimais.")
    if d >= Decimal(10) ** (MAX_DIGITOS - 2):
        raise ValueError("O valor é grande demais (máximo de 18 dígitos, 2 decimais).")
    d = d.quantize(Decimal("0.01"))
    if Decimal(repr(float(d))) != d:
        raise ValueError("O valor não pode ser enviado de modo exato; use um valor menor.")
    return d


@dataclass(frozen=True)
class PedidoPcont:
    pa: str
    opcao: Opcao
    valor_parcial: Decimal | None = None

    def __post_init__(self) -> None:
        if not PA_VALIDO.fullmatch(self.pa) or int(self.pa[3:]) < ANO_INICIAL:
            raise ValueError("Informe o período de apuração no formato MM/AAAA, como 08/2026.")
        if self.opcao is Opcao.PARCIAL:
            if self.valor_parcial is None:
                raise ValueError("No pagamento parcial, informe o valor parcial do DARF.")
            object.__setattr__(self, "valor_parcial", _dinheiro(self.valor_parcial))
        elif self.valor_parcial is not None:
            raise ValueError("No pagamento total não se informa valor parcial.")

    def corpo(self) -> dict:
        corpo: dict = {"urlRetorno": "", "pa": self.pa, "opcaoPagamento": self.opcao.value}
        if self.valor_parcial is not None:
            corpo["valorDarfParcial"] = float(self.valor_parcial)
        return corpo

    def parametros(self) -> str:
        return json.dumps(
            {"pa": self.pa, "opcao": self.opcao.value,
             "valor": format(self.valor_parcial, "f") if self.valor_parcial is not None else None},
            sort_keys=True,
        )


@dataclass(frozen=True)
class PedidoRad:
    chaves: tuple[str, ...]
    opcao: Opcao
    valores_parciais: tuple[Decimal, ...] | None = None

    def __post_init__(self) -> None:
        if len(self.chaves) < 1:
            raise ValueError("Informe pelo menos 1 chave de documento fiscal.")
        if len(self.chaves) > MAX_CHAVES:
            raise ValueError(f"Informe no máximo {MAX_CHAVES} chaves por DARF.")
        for chave in self.chaves:
            if not CHAVE_VALIDA.fullmatch(chave):
                raise ValueError("Cada chave deve ter exatamente 44 dígitos.")
        if len(set(self.chaves)) != len(self.chaves):
            raise ValueError("Há chaves duplicadas na lista.")
        if self.opcao is Opcao.PARCIAL:
            if self.valores_parciais is None or len(self.valores_parciais) != len(self.chaves):
                raise ValueError("No pagamento parcial, informe um valor para cada chave, na mesma ordem.")
            object.__setattr__(self, "valores_parciais", tuple(_dinheiro(v) for v in self.valores_parciais))
        elif self.valores_parciais is not None:
            raise ValueError("No pagamento total não se informam valores parciais.")

    def corpo(self) -> dict:
        corpo: dict = {"urlRetorno": "", "chaveDFE": list(self.chaves), "opcaoPagamento": self.opcao.value}
        if self.valores_parciais is not None:
            corpo["valorDarfParcial"] = [float(v) for v in self.valores_parciais]
        return corpo

    def parametros(self) -> str:
        # Forma canônica: a ordem digitada das chaves não distingue pedidos (cada valor segue a sua chave).
        if self.valores_parciais:
            pares = sorted(zip(self.chaves, self.valores_parciais), key=lambda p: p[0])
            chaves = [c for c, _ in pares]
            valores = [format(v, "f") for _, v in pares]
        else:
            chaves, valores = sorted(self.chaves), None
        return json.dumps({"chaves": chaves, "opcao": self.opcao.value, "valores": valores}, sort_keys=True)


@dataclass(frozen=True)
class ResultadoDarf:
    sucesso: bool
    codigo: str
    mensagem: str | None = None
    dados_invalidos: tuple[str, ...] = ()
    chave_pix: str | None = None
    codigo_barras: str | None = None
    link_pdf: str | None = None
    vencimento: str | None = None
    data_maxima: str | None = None
    principal: Decimal | None = None
    multa: Decimal | None = None
    juros: Decimal | None = None
    total: Decimal | None = None


def _valor(grupo: dict, campo: str) -> Decimal | None:
    bruto = grupo.get(campo)
    if bruto is None or isinstance(bruto, bool):
        return None
    try:
        return Decimal(str(bruto))
    except InvalidOperation:
        return None


def _texto(grupo: dict, campo: str) -> str | None:
    valor = grupo.get(campo)
    return valor if isinstance(valor, str) and valor else None


def ler_resultado(conteudo: dict) -> ResultadoDarf:
    """Lê o arquivo de retorno do DARF sem quebrar com campos ausentes ou fora do formato."""
    darf = conteudo.get("darf") if isinstance(conteudo.get("darf"), dict) else {}
    info = conteudo.get("informacoesPagamento") if isinstance(conteudo.get("informacoesPagamento"), dict) else {}
    codigo = conteudo.get("cdRetorno") if isinstance(conteudo.get("cdRetorno"), str) else ""
    invalidos = conteudo.get("dadosInvalidos")
    return ResultadoDarf(
        sucesso=codigo == "DARF_GERADO",
        codigo=codigo,
        mensagem=_texto(conteudo, "mensagem"),
        dados_invalidos=tuple(str(i) for i in invalidos) if isinstance(invalidos, list) else (),
        chave_pix=_texto(darf, "chavePIX"),
        codigo_barras=_texto(darf, "codigoBarras"),
        link_pdf=_texto(darf, "linkDarfPDF"),
        # O schema oficial usa dataVencimento; a página de documentação cita dataMaximaPagamento.
        vencimento=_texto(info, "dataVencimento"),
        data_maxima=_texto(info, "dataMaximaPagamento"),
        principal=_valor(info, "valorDarfPrincipal"),
        multa=_valor(info, "valorDarfMulta"),
        juros=_valor(info, "valorDarfJuros"),
        total=_valor(info, "valorDarfTotal"),
    )


MENSAGENS = {
    "DEBITOS_NAO_ENCONTRADOS": "Nenhum débito encontrado para o período de apuração.",
    "PA_SEM_SALDO_DEVEDOR": "O período de apuração não tem saldo devedor.",
    "VALOR_PARCIAL_SUPERIOR_TOTAL": "O valor parcial é maior que o total devido no período.",
    "PCONT_RECUSADO": "A Receita recusou a emissão do DARF.",
    "PCONT_EXPIRADO": "A solicitação do DARF expirou. Gere outra.",
    "DFE_NAO_ENCONTRADO": "Documento fiscal não encontrado.",
    "DFE_SEM_VALOR_PARA_PAGAMENTO": "O documento fiscal não tem valor a pagar.",
    "CNPJ_NAO_ADQUIRENTE": "O CNPJ informado não é o adquirente do documento fiscal.",
    "VALOR_PARCIAL_SUPERIOR_DFE": "O valor parcial é maior que o valor elegível do documento fiscal.",
    "DADOS_PAGAMENTO_RAD_INVALIDOS": "A soma dos valores principais do DARF deve ser de no mínimo R$ 10,00.",
    "DADOS_DE_ENTRADA_INVALIDOS": "A Receita recusou os dados enviados.",
}


def traduzir_erro(codigo: str) -> str:
    return MENSAGENS.get(codigo, f"Erro da Receita: {codigo}.")

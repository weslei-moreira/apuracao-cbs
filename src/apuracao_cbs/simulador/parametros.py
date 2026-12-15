"""Parâmetros do simulador. Nenhum deles é uma tese: são escolhas do usuário, com a fonte indicada."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation
from typing import Any

COMPETENCIA = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
DECIMAIS = (
    "aliquota_cbs", "fator_aliquota_reduzida", "fracao_credito_desconhecido",
    "fracao_credito_simples", "fracao_credito_mei", "base_compras_pct",
)


def _decimal(valor: Any, nome: str) -> Decimal:
    try:
        d = valor if isinstance(valor, Decimal) else Decimal(str(valor).replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"{nome}: informe um número.") from None
    if not d.is_finite():
        raise ValueError(f"{nome}: informe um número.")
    return d


@dataclass(frozen=True)
class Parametros:
    aliquota_cbs: Decimal  # fração: 0,088 = 8,8%
    modo_preco: str = "repasse"  # repasse: a CBS é somada ao preço; mantido: a CBS sai de dentro do preço atual
    leitura_livros: str = "R1"  # R1: livros no denominador da anulação; R2: fora do numerador e do denominador
    outras_operacoes: str = "imune"  # como tratar a natureza "outras_operacoes"
    excluir_icms_da_base: bool = True  # LC 214/2025, art. 12, § 2º, V (conferir)
    fator_aliquota_reduzida: Decimal = Decimal("0.5")  # fração da alíquota em imóveis (alíquota reduzida)
    fracao_credito_desconhecido: Decimal = Decimal("0.5")  # parte das compras de fornecedor de regime desconhecido que gera crédito
    fracao_credito_simples: Decimal = Decimal("0")  # LC 214/2025, art. 47, § 9º, II: limitado ao recolhido no Simples
    fracao_credito_mei: Decimal = Decimal("0")
    base_compras_pct: Decimal = Decimal("1")  # parte do valor contábil da compra que é base de CBS (sem ICMS/ISS)
    criterio_rateio: str = "B"  # rateio gerencial da anulação: A (pelo crédito) ou B (pelas operações imunes)
    periodo_inicio: str | None = None
    periodo_fim: str | None = None
    eh_exemplo: bool = False

    def __post_init__(self) -> None:
        for nome in DECIMAIS:
            object.__setattr__(self, nome, _decimal(getattr(self, nome), nome))
        if not Decimal(0) < self.aliquota_cbs < Decimal(1):
            raise ValueError("aliquota_cbs: informe uma fração entre 0 e 1 (8,8% = 0,088).")
        for nome in ("fator_aliquota_reduzida", "fracao_credito_desconhecido", "fracao_credito_simples", "fracao_credito_mei"):
            if not Decimal(0) <= getattr(self, nome) <= Decimal(1):
                raise ValueError(f"{nome}: informe uma fração entre 0 e 1.")
        if not Decimal(0) < self.base_compras_pct <= Decimal(1):
            raise ValueError("base_compras_pct: informe uma fração maior que 0 e até 1.")
        for nome, permitidos in (("modo_preco", ("repasse", "mantido")), ("leitura_livros", ("R1", "R2")),
                                 ("outras_operacoes", ("imune", "tributada")), ("criterio_rateio", ("A", "B"))):
            if getattr(self, nome) not in permitidos:
                raise ValueError(f"{nome}: use um destes valores: {', '.join(permitidos)}.")
        for nome in ("periodo_inicio", "periodo_fim"):
            valor = getattr(self, nome)
            if valor is not None and not (isinstance(valor, str) and COMPETENCIA.fullmatch(valor)):
                raise ValueError(f"{nome}: use AAAA-MM, como 2026-11.")
        if self.periodo_inicio and self.periodo_fim and self.periodo_inicio > self.periodo_fim:
            raise ValueError("periodo_inicio: o início do período deve vir antes do fim (confira a ordem).")
        for nome in ("excluir_icms_da_base", "eh_exemplo"):
            if not isinstance(getattr(self, nome), bool):
                raise ValueError(f"{nome}: use verdadeiro ou falso.")

    def para_dict(self) -> dict[str, Any]:
        return {f.name: (str(getattr(self, f.name)) if f.name in DECIMAIS else getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def de_dict(cls, dados: dict[str, Any]) -> "Parametros":
        conhecidos = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in dados.items() if k in conhecidos})

    @classmethod
    def exemplo(cls) -> "Parametros":
        """Valores de EXEMPLO para a tela começar preenchida. A alíquota de 8,8% é a do exemplo oficial da
        Receita (não é a alíquota de 2027); o usuário deve trocar todos os valores pelos que o jurídico definir."""
        return cls(aliquota_cbs=Decimal("0.088"), eh_exemplo=True)

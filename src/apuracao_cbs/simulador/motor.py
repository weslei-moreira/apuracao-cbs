"""Motor do simulador: cenários A, A2, B e B2 mês a mês, com anulação de crédito e rateio gerencial.

Só calcula. As teses (tributar ou imune, leitura dos livros, critério de rateio) vêm dos parâmetros.
Anulação mensal sobre o CNPJ inteiro: Decreto 12.955/2026 e Resolução CGIBS 6/2026, art. 52, § 1º
(base: LC 214/2025, art. 51, § 1º). Livros não provocam anulação (LC 214/2025, art. 51, § 2º, II).
Crédito do mês paga débito do mês e dos meses seguintes, nunca o de meses anteriores (art. 53).
Tudo é SIMULAÇÃO: o resultado oficial é o da apuração da Receita.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from apuracao_cbs.simulador.parametros import Parametros

# código -> (tese sobre as vendas que não são livros, de onde vêm os créditos)
CENARIOS = {
    "A": ("tributar", "lojas"),
    "A2": ("tributar", "raiz"),
    "B": ("imune", "lojas"),
    "B2": ("imune", "raiz"),
}
ROTULOS = {
    "A": "A — tributar as vendas, crédito só das lojas",
    "A2": "A2 — tributar as vendas, crédito da raiz inteira",
    "B": "B — imunidade nas vendas, crédito só das lojas",
    "B2": "B2 — imunidade nas vendas, crédito da raiz inteira",
}
# venda_tributavel: a única classe que a tese (tributar x imunidade) muda.
# sempre_tributavel: aluguel tributado (e "outras" tributadas): mantêm débito e ficam fora do numerador em qualquer cenário.
CLASSES = {
    "livro": "livro", "tributada_exceto_livros": "venda_tributavel", "aluguel_tributado": "sempre_tributavel",
    "imune_exceto_livros": "imune", "aluguel_imune": "imune",
}
FATOR_CATEGORIA = {"bem_servico_comum": None, "imovel_aliquota_reduzida": "reduzida", "livro": Decimal(0), "sem_credito": Decimal(0)}
CENTAVO = Decimal(1)


@dataclass(frozen=True)
class Operacao:
    cnpj: str
    competencia: str
    natureza: str
    valor_bruto: int  # centavos
    desconto: int = 0
    icms: int = 0


@dataclass(frozen=True)
class Compra:
    cnpj: str
    competencia: str
    categoria: str
    valor: int  # centavos
    fornecedor_regime: str = "desconhecido"


@dataclass(frozen=True)
class Entradas:
    operacoes: tuple[Operacao, ...]
    compras: tuple[Compra, ...]
    lojas: frozenset[str]  # CNPJs com atividade comercial (vende = S)
    nomes: dict[str, str] = field(default_factory=dict)
    inativos: frozenset[str] = frozenset()  # CNPJs marcados como inativos no cadastro


@dataclass(frozen=True)
class MesResultado:
    competencia: str
    base_tributavel: int
    debito: int
    creditos: int
    razao: Decimal
    anulacao: int
    creditos_liquidos: int
    saldo_inicial: int
    usado: int
    a_pagar: int
    saldo_final: int


@dataclass(frozen=True)
class Totais:
    debito: int = 0
    creditos: int = 0
    anulacao: int = 0
    creditos_liquidos: int = 0
    a_pagar: int = 0
    saldo_credor_final: int = 0


@dataclass(frozen=True)
class LinhaRateio:
    competencia: str
    cnpj: str
    nome: str | None
    anulacao: int
    criterio: str  # A ou B (o efetivamente usado)


@dataclass(frozen=True)
class ResultadoCenario:
    codigo: str
    rotulo: str
    meses: list[MesResultado]
    totais: Totais
    rateio: list[LinhaRateio]


@dataclass(frozen=True)
class Simulacao:
    parametros: Parametros
    cenarios: dict[str, ResultadoCenario]
    avisos: list[str]


def _arredondar(valor: Decimal) -> int:
    return int(valor.quantize(CENTAVO, rounding=ROUND_HALF_UP))


def distribuir(total: int, pesos: dict[str, Decimal]) -> dict[str, int]:
    """Reparte `total` centavos conforme os pesos, pelo método do maior resto: a soma fecha sempre."""
    if not pesos:
        return {}
    soma = sum(pesos.values())
    if soma <= 0 or total == 0:
        return {k: 0 for k in pesos}
    cotas = {k: Decimal(total) * v / soma for k, v in pesos.items()}
    base = {k: int(c) for k, c in cotas.items()}
    sobra = total - sum(base.values())
    for k in sorted(cotas, key=lambda k: (cotas[k] - base[k], k), reverse=True)[:sobra]:
        base[k] += 1
    return base


def _classe(natureza: str, p: Parametros) -> str:
    if natureza == "outras_operacoes":
        return "imune" if p.outras_operacoes == "imune" else "sempre_tributavel"
    return CLASSES[natureza]


def _credito_da_compra(c: Compra, p: Parametros) -> Decimal:
    fator = FATOR_CATEGORIA.get(c.categoria, Decimal(0))
    fator = p.fator_aliquota_reduzida if fator == "reduzida" else (Decimal(1) if fator is None else fator)
    regime = {"normal": Decimal(1), "simples": p.fracao_credito_simples, "mei": p.fracao_credito_mei}.get(
        c.fornecedor_regime, p.fracao_credito_desconhecido)
    return Decimal(c.valor) * p.base_compras_pct * p.aliquota_cbs * fator * regime


def simular(entradas: Entradas, p: Parametros) -> Simulacao:
    ops: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    for o in entradas.operacoes:
        base = o.valor_bruto - o.desconto - (o.icms if p.excluir_icms_da_base else 0)
        ops[o.competencia][o.cnpj][_classe(o.natureza, p)] += max(0, base)
    soltos: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for c in entradas.compras:
        soltos[c.competencia][c.cnpj] += _credito_da_compra(c, p)
    creditos = {m: {cnpj: _arredondar(v) for cnpj, v in por.items()} for m, por in soltos.items()}

    meses = sorted(m for m in {*ops, *creditos}
                   if (p.periodo_inicio is None or m >= p.periodo_inicio) and (p.periodo_fim is None or m <= p.periodo_fim))
    avisos: list[str] = []
    if not meses:
        avisos.append("Sem dados para simular: importe as operações de saída e as compras e confira o período.")
    if not entradas.lojas:
        avisos.append("Nenhum estabelecimento ativo com “vende = S” no cadastro: os cenários A e B ficam sem crédito. "
                      "Marque as lojas na tela Estabelecimentos.")
    if p.periodo_inicio and any(m < p.periodo_inicio for m in {*ops, *creditos}):
        avisos.append(f"Há dados anteriores a {p.periodo_inicio}; o saldo credor desses meses não foi levado para o período.")
    if not Decimal("0.005") <= p.aliquota_cbs <= Decimal("0.30"):
        avisos.append(f"A alíquota de {p.aliquota_cbs * 100:.3f}% está fora da faixa usual (0,5% a 30%): "
                      "confira se digitou em % (8,8) e não como fração (0,088).")
    for m in meses:
        tem_credito = any(v > 0 for v in creditos.get(m, {}).values())
        tem_operacao = any(v for por in ops.get(m, {}).values() for v in por.values())
        if tem_credito and not tem_operacao:
            avisos.append(f"{m}: há crédito sem operações de saída no mês; a anulação não foi calculada (razão 0) "
                          "e o crédito aparece integral.")
    cenarios = {codigo: _cenario(codigo, tese, pool, meses, ops, creditos, entradas, p)
                for codigo, (tese, pool) in CENARIOS.items()}
    desconhecidos = {o.cnpj for o in entradas.operacoes if o.cnpj not in entradas.nomes} | \
                    {c.cnpj for c in entradas.compras if c.cnpj not in entradas.nomes}
    if desconhecidos:
        avisos.append(f"{len(desconhecidos)} CNPJ(s) com dados mas sem cadastro; não são tratados como loja.")
    inativos = {o.cnpj for o in entradas.operacoes if o.cnpj in entradas.inativos} | \
               {c.cnpj for c in entradas.compras if c.cnpj in entradas.inativos}
    if inativos:
        avisos.append(f"{len(inativos)} CNPJ(s) inativo(s) no cadastro têm dados e não são tratados como loja.")
    return Simulacao(p, cenarios, list(dict.fromkeys(avisos)))


def _cenario(codigo, tese, pool, meses, ops, creditos, entradas, p) -> ResultadoCenario:
    resultado: list[MesResultado] = []
    rateio: list[LinhaRateio] = []
    saldo = 0
    for mes in meses:
        por_cnpj = ops.get(mes, {})
        soma = lambda classe: sum(v.get(classe, 0) for v in por_cnpj.values())  # noqa: E731
        venda, sempre, imune, livro = soma("venda_tributavel"), soma("sempre_tributavel"), soma("imune"), soma("livro")
        tributavel = venda + sempre  # tudo o que gera débito quando as vendas são tributadas
        numerador = imune + (venda if tese == "imune" else 0)
        denominador = imune + tributavel + (livro if p.leitura_livros == "R1" else 0)
        razao = Decimal(numerador) / Decimal(denominador) if denominador > 0 else Decimal(0)
        fator = p.aliquota_cbs if p.modo_preco == "repasse" else p.aliquota_cbs / (1 + p.aliquota_cbs)
        # tese "imune": as vendas saem do débito; aluguel tributado e outras tributadas continuam com débito
        debito = _arredondar(Decimal(tributavel if tese == "tributar" else sempre) * fator)
        do_mes = {c: v for c, v in creditos.get(mes, {}).items() if pool == "raiz" or c in entradas.lojas}
        brutos = sum(do_mes.values())
        anulacao = _arredondar(Decimal(brutos) * razao)
        liquidos = brutos - anulacao
        disponivel = saldo + liquidos
        usado = min(debito, disponivel)
        resultado.append(MesResultado(mes, tributavel, debito, brutos, razao, anulacao, liquidos, saldo,
                                      usado, debito - usado, disponivel - usado))
        saldo = disponivel - usado
        if anulacao > 0:
            rateio += _ratear(mes, anulacao, tese, p.criterio_rateio, do_mes, por_cnpj, entradas)
    totais = Totais(
        sum(m.debito for m in resultado), sum(m.creditos for m in resultado), sum(m.anulacao for m in resultado),
        sum(m.creditos_liquidos for m in resultado), sum(m.a_pagar for m in resultado), saldo,
    )
    return ResultadoCenario(codigo, ROTULOS[codigo], resultado, totais, rateio)


def _ratear(mes, anulacao, tese, criterio, do_mes, por_cnpj, entradas) -> list[LinhaRateio]:
    """Critério A: pelo crédito de cada CNPJ. Critério B: pelas operações imunes de cada CNPJ (no cenário de
    imunidade, as vendas também contam). Anulação > 0 implica numerador > 0, logo sempre há peso no critério B."""
    if criterio == "B":
        pesos = {c: Decimal(v.get("imune", 0) + (v.get("venda_tributavel", 0) if tese == "imune" else 0))
                 for c, v in por_cnpj.items()}
        pesos = {c: w for c, w in pesos.items() if w > 0}
    else:
        pesos = {c: Decimal(v) for c, v in do_mes.items() if v > 0}
    partes = distribuir(anulacao, pesos)
    return [LinhaRateio(mes, c, entradas.nomes.get(c), v, criterio) for c, v in sorted(partes.items()) if v]

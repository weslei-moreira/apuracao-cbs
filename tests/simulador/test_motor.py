from decimal import Decimal

import pytest

from apuracao_cbs.simulador.motor import (
    CENARIOS,
    Compra,
    Entradas,
    Operacao,
    distribuir,
    simular,
)
from apuracao_cbs.simulador.parametros import Parametros

LOJA, IGREJA = "12345678000276", "12345678000195"


def p(**campos):
    base = dict(aliquota_cbs=Decimal("0.10"), modo_preco="repasse", leitura_livros="R1")
    base.update(campos)
    return Parametros(**base)


def op(cnpj, natureza, valor, mes="2026-11", desconto=0, icms=0):
    return Operacao(cnpj, mes, natureza, valor * 100, desconto * 100, icms * 100)


def compra(cnpj, categoria, valor, mes="2026-11", regime="normal"):
    return Compra(cnpj, mes, categoria, valor * 100, regime)


def entradas(operacoes, compras, lojas=(LOJA,)):
    return Entradas(tuple(operacoes), tuple(compras), frozenset(lojas), {LOJA: "Livraria", IGREJA: "Igreja"})


BASE = [
    op(LOJA, "livro", 1000), op(LOJA, "tributada_exceto_livros", 500), op(IGREJA, "aluguel_imune", 200),
]
COMPRAS = [
    compra(LOJA, "bem_servico_comum", 400), compra(IGREJA, "bem_servico_comum", 200),
    compra(LOJA, "imovel_aliquota_reduzida", 100), compra(LOJA, "livro", 300),
]


def mes(sim, codigo, i=0):
    return sim.cenarios[codigo].meses[i]


def reais(c):
    return Decimal(c) / 100


def test_os_quatro_cenarios_existem():
    assert set(CENARIOS) == {"A", "A2", "B", "B2"}


def test_cenario_a_tributar_com_credito_so_das_lojas():
    sim = simular(entradas(BASE, COMPRAS), p())
    m = mes(sim, "A")
    assert reais(m.creditos) == Decimal("45.00")          # 400*10% + 100*10%*50%; livro não gera crédito
    assert reais(m.debito) == Decimal("50.00")            # 500 * 10%
    assert reais(m.anulacao) == Decimal("5.29")           # 45 * 200/1700 (R1)
    assert reais(m.a_pagar) == Decimal("10.29") and m.saldo_final == 0


def test_cenario_a2_tributar_com_credito_da_raiz():
    m = mes(simular(entradas(BASE, COMPRAS), p()), "A2")
    assert reais(m.creditos) == Decimal("65.00") and reais(m.anulacao) == Decimal("7.65")
    assert m.a_pagar == 0 and reais(m.saldo_final) == Decimal("7.35")


def test_cenario_b_imunidade_subjetiva_sem_debito_com_anulacao_maior():
    sim = simular(entradas(BASE, COMPRAS), p())
    b, b2 = mes(sim, "B"), mes(sim, "B2")
    assert b.debito == 0 and reais(b.anulacao) == Decimal("18.53")       # 45 * 700/1700
    assert reais(b.creditos_liquidos) == Decimal("26.47") and reais(b.saldo_final) == Decimal("26.47")
    assert reais(b2.anulacao) == Decimal("26.76") and reais(b2.saldo_final) == Decimal("38.24")


def test_leitura_r2_tira_os_livros_do_denominador():
    m = mes(simular(entradas(BASE, COMPRAS), p(leitura_livros="R2")), "A")
    assert reais(m.anulacao) == Decimal("12.86")           # 45 * 200/700
    assert mes(simular(entradas(BASE, COMPRAS), p(leitura_livros="R2")), "B").razao == Decimal("1")  # tudo imune


def test_modo_preco_mantido_tira_a_cbs_de_dentro_do_preco():
    m = mes(simular(entradas(BASE, COMPRAS), p(modo_preco="mantido")), "A")
    assert reais(m.debito) == Decimal("45.45")             # 500 * 0.10 / 1.10


def test_icms_e_desconto_saem_da_base_do_debito():
    ops = [op(LOJA, "tributada_exceto_livros", 500, desconto=50, icms=60)]
    assert reais(mes(simular(entradas(ops, []), p()), "A").debito) == Decimal("39.00")   # (500-50-60)*10%
    assert reais(mes(simular(entradas(ops, []), p(excluir_icms_da_base=False)), "A").debito) == Decimal("45.00")


def test_regime_do_fornecedor_limita_o_credito():
    compras = [compra(LOJA, "bem_servico_comum", 1000, regime="simples"),
               compra(LOJA, "bem_servico_comum", 1000, regime="desconhecido"),
               compra(LOJA, "bem_servico_comum", 1000, regime="mei"),
               compra(LOJA, "bem_servico_comum", 1000, regime="normal")]
    m = mes(simular(entradas([op(LOJA, "livro", 1)], compras), p(fracao_credito_desconhecido=Decimal("0.5"))), "A")
    assert reais(m.creditos) == Decimal("150.00")          # 0 (simples) + 50 (desconhecido) + 0 (mei) + 100 (normal)


def test_base_percentual_das_compras_e_aliquota_reduzida():
    compras = [compra(LOJA, "bem_servico_comum", 1000), compra(LOJA, "imovel_aliquota_reduzida", 1000)]
    m = mes(simular(entradas([op(LOJA, "livro", 1)], compras), p(base_compras_pct=Decimal("0.85"), fator_aliquota_reduzida=Decimal("0.4"))), "A")
    assert reais(m.creditos) == Decimal("119.00")          # 1000*.85*.10 + 1000*.85*.10*.4


def test_outras_operacoes_conforme_o_parametro():
    ops = [op(LOJA, "tributada_exceto_livros", 500), op(LOJA, "outras_operacoes", 500)]
    imune = mes(simular(entradas(ops, [compra(LOJA, "bem_servico_comum", 1000)]), p(outras_operacoes="imune")), "A")
    trib = mes(simular(entradas(ops, [compra(LOJA, "bem_servico_comum", 1000)]), p(outras_operacoes="tributada")), "A")
    assert imune.razao == Decimal("500") / Decimal("1000") and imune.debito == 5000
    assert trib.razao == 0 and trib.debito == 10000


def test_saldo_credor_passa_para_o_mes_seguinte_mas_nunca_para_tras():
    ops = [op(LOJA, "tributada_exceto_livros", 100, mes="2026-10"), op(LOJA, "tributada_exceto_livros", 1000, mes="2026-11"),
           op(LOJA, "tributada_exceto_livros", 1000, mes="2026-12")]
    compras = [compra(LOJA, "bem_servico_comum", 2000, mes="2026-10"), compra(LOJA, "bem_servico_comum", 0, mes="2026-12")]
    ms = simular(entradas(ops, compras), p()).cenarios["A"].meses
    assert [m.competencia for m in ms] == ["2026-10", "2026-11", "2026-12"]
    assert ms[0].a_pagar == 0 and reais(ms[0].saldo_final) == Decimal("190.00")         # 200 - 10
    assert ms[1].a_pagar == 0 and reais(ms[1].saldo_final) == Decimal("90.00")           # 190 - 100
    assert reais(ms[2].a_pagar) == Decimal("10.00") and ms[2].saldo_final == 0            # 100 - 90


def test_credito_de_um_mes_nao_paga_debito_de_mes_anterior():
    ops = [op(LOJA, "tributada_exceto_livros", 1000, mes="2026-10"), op(LOJA, "livro", 1, mes="2026-11")]
    compras = [compra(LOJA, "bem_servico_comum", 5000, mes="2026-11")]
    t = simular(entradas(ops, compras), p()).cenarios["A"]
    assert reais(t.meses[0].a_pagar) == Decimal("100.00")                                 # outubro não usa o crédito de novembro
    assert reais(t.totais.saldo_credor_final) > 0


def test_totais_batem_com_a_soma_dos_meses():
    ops = BASE + [op(LOJA, "tributada_exceto_livros", 300, mes="2026-12")]
    t = simular(entradas(ops, COMPRAS), p()).cenarios["A"]
    assert t.totais.debito == sum(m.debito for m in t.meses) and t.totais.a_pagar == sum(m.a_pagar for m in t.meses)
    assert t.totais.anulacao == sum(m.anulacao for m in t.meses)
    assert t.totais.saldo_credor_final == t.meses[-1].saldo_final


def test_sem_denominador_nao_divide_por_zero():
    sim = simular(entradas([], [compra(LOJA, "bem_servico_comum", 100)]), p())
    m = mes(sim, "A")
    assert m.razao == 0 and reais(m.creditos) == Decimal("10.00") and m.anulacao == 0


def test_periodo_filtra_as_competencias():
    ops = BASE + [op(LOJA, "tributada_exceto_livros", 300, mes="2026-12")]
    sim = simular(entradas(ops, COMPRAS), p(periodo_inicio="2026-12"))
    assert [m.competencia for m in sim.cenarios["A"].meses] == ["2026-12"]


def test_nao_ha_dados_devolve_cenarios_vazios_com_aviso():
    sim = simular(entradas([], []), p())
    assert all(c.meses == [] and c.totais.a_pagar == 0 for c in sim.cenarios.values())
    assert any("sem dados" in a.lower() for a in sim.avisos)


# ---------------- rateio gerencial ----------------
def test_distribuir_conserva_o_total_com_maior_resto():
    r = distribuir(100, {"a": Decimal(1), "b": Decimal(1), "c": Decimal(1)})
    assert sum(r.values()) == 100 and sorted(r.values()) == [33, 33, 34]
    assert distribuir(0, {"a": Decimal(1)}) == {"a": 0}
    assert distribuir(10, {}) == {}


def rateio(sim, codigo, mes="2026-11"):
    return {l.cnpj: l.anulacao for l in sim.cenarios[codigo].rateio if l.competencia == mes}


def test_criterio_a_divide_a_anulacao_pelo_credito_de_cada_cnpj():
    sim = simular(entradas(BASE, COMPRAS), p(criterio_rateio="A"))
    r = rateio(sim, "A2")
    assert sum(r.values()) == mes(sim, "A2").anulacao
    assert r[LOJA] > r[IGREJA] > 0      # loja: 45 de crédito; igreja: 20


def test_criterio_b_cobra_das_unidades_que_geram_as_operacoes_imunes():
    sim = simular(entradas(BASE, COMPRAS), p(criterio_rateio="B"))
    assert rateio(sim, "A2") == {IGREJA: mes(sim, "A2").anulacao}               # só a igreja tem operação imune (aluguel)
    b = rateio(sim, "B2")
    assert sum(b.values()) == mes(sim, "B2").anulacao and b[LOJA] > b[IGREJA]   # no cenário B as vendas da loja também são imunes


def test_criterio_b_sempre_tem_peso_quando_ha_anulacao():
    # anulação > 0 exige numerador > 0, e o numerador é exatamente o peso do critério B
    sim = simular(entradas(BASE, COMPRAS), p(criterio_rateio="B"))
    for codigo in CENARIOS:
        for m in sim.cenarios[codigo].meses:
            if m.anulacao > 0:
                assert sum(l.anulacao for l in sim.cenarios[codigo].rateio if l.competencia == m.competencia) == m.anulacao
                assert all(l.criterio == "B" for l in sim.cenarios[codigo].rateio)


def test_rateio_so_aparece_quando_ha_anulacao():
    sim = simular(entradas([op(LOJA, "tributada_exceto_livros", 500)], [compra(LOJA, "bem_servico_comum", 100)]), p())
    assert sim.cenarios["A"].rateio == []


# ---------------- parâmetros ----------------
@pytest.mark.parametrize("campo,valor", [
    ("aliquota_cbs", Decimal("0")), ("aliquota_cbs", Decimal("1")), ("aliquota_cbs", Decimal("-0.1")),
    ("fator_aliquota_reduzida", Decimal("1.5")), ("fracao_credito_desconhecido", Decimal("-0.1")),
    ("base_compras_pct", Decimal("0")), ("modo_preco", "outro"), ("leitura_livros", "R3"),
    ("outras_operacoes", "talvez"), ("criterio_rateio", "C"), ("periodo_inicio", "11/2026"),
])
def test_parametros_invalidos(campo, valor):
    with pytest.raises(ValueError):
        p(**{campo: valor})


def test_parametros_ida_e_volta_em_json_e_exemplo():
    original = p(fracao_credito_simples=Decimal("0.25"), periodo_inicio="2026-01", periodo_fim="2026-12")
    assert Parametros.de_dict(original.para_dict()) == original
    assert Parametros.exemplo().aliquota_cbs > 0 and Parametros.exemplo().eh_exemplo


# ---------------- achados da revisão ----------------
def test_aluguel_tributado_continua_tributado_na_tese_de_imunidade_das_vendas():
    ops = [op(LOJA, "tributada_exceto_livros", 500), op(IGREJA, "aluguel_tributado", 1000), op(IGREJA, "aluguel_imune", 100)]
    compras = [compra(LOJA, "bem_servico_comum", 1000), compra(IGREJA, "bem_servico_comum", 1000)]
    sim = simular(entradas(ops, compras), p())
    b = mes(sim, "B2")
    assert reais(b.debito) == Decimal("100.00")          # só o aluguel tributado (1000 * 10%); a venda é imune
    assert b.razao == Decimal(600) / Decimal(1600)       # imune (100) + vendas (500) sobre tudo (1600): o aluguel tributado fica fora do numerador
    a = mes(sim, "A2")
    assert reais(a.debito) == Decimal("150.00") and a.razao == Decimal(100) / Decimal(1600)
    # no rateio B de B2 a igreja só recebe pelas operações imunes dela (o aluguel tributado não pesa)
    pesos = {l.cnpj: l.anulacao for l in sim.cenarios["B2"].rateio}
    assert pesos[LOJA] > pesos[IGREJA]


def test_outras_operacoes_tributadas_tambem_nao_viram_imunes_em_b():
    ops = [op(LOJA, "tributada_exceto_livros", 500), op(LOJA, "outras_operacoes", 500)]
    sim = simular(entradas(ops, [compra(LOJA, "bem_servico_comum", 1000)]), p(outras_operacoes="tributada"))
    assert reais(mes(sim, "B").debito) == Decimal("50.00") and mes(sim, "B").razao == Decimal(500) / Decimal(1000)


def test_aviso_quando_nao_ha_loja_cadastrada():
    sim = simular(entradas(BASE, COMPRAS, lojas=()), p())
    assert any("vende" in a.lower() for a in sim.avisos)


def test_aviso_de_cnpj_sem_cadastro_mesmo_com_cadastro_parcial():
    estranho = "12345678000999"
    sim = simular(entradas(BASE + [op(estranho, "livro", 1)], COMPRAS), p())
    assert any("sem cadastro" in a for a in sim.avisos)


def test_aviso_de_loja_inativa_com_dados():
    e = Entradas(tuple(BASE), tuple(COMPRAS), frozenset(), {LOJA: "L", IGREJA: "I"}, inativos=frozenset({LOJA}))
    assert any("inativ" in a.lower() for a in simular(e, p()).avisos)


def test_aviso_de_credito_em_mes_sem_operacoes():
    sim = simular(entradas([op(LOJA, "livro", 1, mes="2026-10")], [compra(LOJA, "bem_servico_comum", 100, mes="2026-11")]), p())
    assert any("2026-11" in a and "sem operações" in a for a in sim.avisos)


def test_aviso_de_aliquota_fora_da_faixa_usual():
    assert any("faixa" in a for a in simular(entradas(BASE, COMPRAS), p(aliquota_cbs=Decimal("0.00088"))).avisos)
    assert any("faixa" in a for a in simular(entradas(BASE, COMPRAS), p(aliquota_cbs=Decimal("0.88"))).avisos)
    assert not any("faixa" in a for a in simular(entradas(BASE, COMPRAS), p(aliquota_cbs=Decimal("0.088"))).avisos)


def test_periodo_invertido_e_erro_e_saldo_anterior_ao_periodo_gera_aviso():
    with pytest.raises(ValueError, match="ordem"):
        p(periodo_inicio="2026-12", periodo_fim="2026-11")
    ops = BASE + [op(LOJA, "tributada_exceto_livros", 300, mes="2026-12")]
    sim = simular(entradas(ops, COMPRAS), p(periodo_inicio="2026-12"))
    assert any("anteriores a 2026-12" in a for a in sim.avisos)


def test_booleanos_estritos():
    with pytest.raises(ValueError):
        p(excluir_icms_da_base="false")
    with pytest.raises(ValueError):
        p(eh_exemplo="sim")

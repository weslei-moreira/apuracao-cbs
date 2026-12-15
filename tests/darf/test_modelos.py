from decimal import Decimal

import pytest

from apuracao_cbs.darf.modelos import (
    Opcao,
    PedidoPcont,
    PedidoRad,
    ler_resultado,
    traduzir_erro,
)

CHAVE_A = "35250905062033000260550018643570591375693811"
CHAVE_B = "35250905062033000260550018643570591375655555"


def test_pcont_total_corpo():
    p = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL)
    assert p.corpo() == {"urlRetorno": "", "pa": "08/2026", "opcaoPagamento": "PAGAMENTO_TOTAL"}


def test_pcont_parcial_corpo_com_valor_numerico():
    p = PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=Decimal("1500.75"))
    corpo = p.corpo()
    assert corpo["opcaoPagamento"] == "PAGAMENTO_PARCIAL" and corpo["valorDarfParcial"] == 1500.75


@pytest.mark.parametrize("pa", ["13/2026", "1/2026", "08-2026", "08/26", "", "00/2026"])
def test_pcont_pa_invalido(pa):
    with pytest.raises(ValueError, match="período de apuração"):
        PedidoPcont(pa=pa, opcao=Opcao.TOTAL)


def test_pcont_parcial_exige_valor_e_total_proibe():
    with pytest.raises(ValueError, match="valor parcial"):
        PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL)
    with pytest.raises(ValueError, match="valor parcial"):
        PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL, valor_parcial=Decimal("10"))


@pytest.mark.parametrize("valor", [Decimal("0"), Decimal("-1.00"), Decimal("1.005"), Decimal("1" + "0" * 17)])
def test_valor_invalido(valor):
    with pytest.raises(ValueError, match="valor"):
        PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=valor)


def test_rad_total_corpo():
    p = PedidoRad(chaves=(CHAVE_A,), opcao=Opcao.TOTAL)
    assert p.corpo() == {"urlRetorno": "", "chaveDFE": [CHAVE_A], "opcaoPagamento": "PAGAMENTO_TOTAL"}


def test_rad_parcial_valores_na_mesma_ordem():
    p = PedidoRad(
        chaves=(CHAVE_A, CHAVE_B), opcao=Opcao.PARCIAL,
        valores_parciais=(Decimal("10.00"), Decimal("1000.00")),
    )
    assert p.corpo()["valorDarfParcial"] == [10.0, 1000.0]


def test_rad_recusa_duplicadas_vazias_e_mais_de_99():
    with pytest.raises(ValueError, match="duplicad"):
        PedidoRad(chaves=(CHAVE_A, CHAVE_A), opcao=Opcao.TOTAL)
    with pytest.raises(ValueError, match="pelo menos 1"):
        PedidoRad(chaves=(), opcao=Opcao.TOTAL)
    chaves = tuple(f"{i:044d}" for i in range(100))
    with pytest.raises(ValueError, match="99"):
        PedidoRad(chaves=chaves, opcao=Opcao.TOTAL)


@pytest.mark.parametrize("chave", ["123", CHAVE_A + "0", "A" * 44, ""])
def test_rad_chave_deve_ter_44_digitos(chave):
    with pytest.raises(ValueError, match="44 dígitos"):
        PedidoRad(chaves=(chave,), opcao=Opcao.TOTAL)


def test_rad_parcial_quantidades_divergentes():
    with pytest.raises(ValueError, match="um valor para cada chave"):
        PedidoRad(chaves=(CHAVE_A, CHAVE_B), opcao=Opcao.PARCIAL, valores_parciais=(Decimal("10"),))
    with pytest.raises(ValueError, match="valores parciais"):
        PedidoRad(chaves=(CHAVE_A,), opcao=Opcao.TOTAL, valores_parciais=(Decimal("10"),))


def test_parametros_sao_canonicos_e_distinguem_pedidos():
    a = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL).parametros()
    assert a == PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL).parametros()
    assert a != PedidoPcont(pa="09/2026", opcao=Opcao.TOTAL).parametros()
    assert "urlRetorno" not in a


def test_resultado_pcont_gerado():
    r = ler_resultado({
        "tiqueteSolicitacao": "T", "cdRetorno": "DARF_GERADO",
        "darf": {"chavePIX": "pix", "codigoBarras": "8587", "linkDarfPDF": "https://exemplo/x.pdf"},
        "informacoesPagamento": {"dataVencimento": "2026-08-13", "valorDarfPrincipal": 1500.75,
                                 "valorDarfMulta": 25.10, "valorDarfJuros": 10.25, "valorDarfTotal": 1536.10},
    })
    assert r.sucesso and r.vencimento == "2026-08-13"
    assert r.principal == Decimal("1500.75") and r.multa == Decimal("25.10") and r.total == Decimal("1536.10")
    assert (r.chave_pix, r.codigo_barras, r.link_pdf) == ("pix", "8587", "https://exemplo/x.pdf")


def test_resultado_guarda_vencimento_e_data_maxima_separados():
    r = ler_resultado({"cdRetorno": "DARF_GERADO", "darf": {"chavePIX": "p", "codigoBarras": "c", "linkDarfPDF": "l"},
                       "informacoesPagamento": {"dataMaximaPagamento": "2026-08-13", "valorDarfPrincipal": 115.55,
                                                "valorDarfTotal": 115.55}})
    assert r.vencimento is None and r.data_maxima == "2026-08-13" and r.multa is None


def test_resultado_de_erro_nao_quebra():
    r = ler_resultado({"cdRetorno": "DADOS_DE_ENTRADA_INVALIDOS", "mensagem": "Chaves duplicadas.",
                       "dadosInvalidos": ["chaveDFE[0, 1]"]})
    assert not r.sucesso and r.mensagem == "Chaves duplicadas." and r.dados_invalidos == ("chaveDFE[0, 1]",)
    assert r.chave_pix is None and r.total is None


def test_resultado_de_lixo_nao_quebra():
    r = ler_resultado({"darf": "texto", "informacoesPagamento": [1]})
    assert not r.sucesso and r.codigo == ""


def test_traduzir_erro():
    assert "saldo devedor" in traduzir_erro("PA_SEM_SALDO_DEVEDOR").lower()
    assert "adquirente" in traduzir_erro("CNPJ_NAO_ADQUIRENTE").lower()
    assert "DESCONHECIDO_X" in traduzir_erro("DESCONHECIDO_X")


@pytest.mark.parametrize("a,b", [("1500.7", "1500.70"), ("1000", "1000.00"), ("1E+3", "1000.00"), ("0.5", "0.50")])
def test_valores_equivalentes_geram_o_mesmo_parametro(a, b):
    pa = PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=a)
    pb = PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=b)
    assert pa.parametros() == pb.parametros()
    assert "E+" not in pa.parametros()


def test_rad_mesmas_chaves_em_outra_ordem_geram_o_mesmo_parametro():
    a = PedidoRad(chaves=(CHAVE_A, CHAVE_B), opcao=Opcao.PARCIAL, valores_parciais=("10", "20.5"))
    b = PedidoRad(chaves=(CHAVE_B, CHAVE_A), opcao=Opcao.PARCIAL, valores_parciais=("20.50", "10.00"))
    assert a.parametros() == b.parametros()
    c = PedidoRad(chaves=(CHAVE_A, CHAVE_B), opcao=Opcao.PARCIAL, valores_parciais=("20.50", "10.00"))
    assert a.parametros() != c.parametros()  # valores trocados entre as chaves são outro pedido


def test_valor_que_o_float_nao_representa_e_recusado():
    with pytest.raises(ValueError, match="exato"):
        PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=Decimal("1234567890123456.78"))


@pytest.mark.parametrize("pa", ["01/0000", "12/2025"])
def test_pa_anterior_a_2026_e_recusado(pa):
    with pytest.raises(ValueError, match="período de apuração"):
        PedidoPcont(pa=pa, opcao=Opcao.TOTAL)

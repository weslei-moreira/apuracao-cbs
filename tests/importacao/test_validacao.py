import pytest

from apuracao_cbs.importacao.esquemas import DATASETS, calcular_dv, cnpj_valido, validar, verificar_cabecalho

CNPJ_A = "12345678000195"  # DV válido, número fictício
CNPJ_B = "12345678000276"


def so_erros(nome, linhas):
    return validar(DATASETS[nome], linhas)[1]


@pytest.mark.parametrize("cnpj,ok", [(CNPJ_A, True), (CNPJ_B, True), ("12345678000196", False),
                                      ("11111111111111", False), ("123", False), ("", False)])
def test_cnpj_valido(cnpj, ok):
    assert cnpj_valido(cnpj) is ok


def test_estabelecimento_valido_normaliza():
    validas, erros = validar(DATASETS["estabelecimentos"], [
        {"cnpj": "12.345.678/0001-95", "nome": " Loja Um ", "tipo": "LOJA", "vende": "s",
         "enquadramento_imunidade": "", "ativo": ""}])
    assert erros == []
    assert validas[0]["cnpj"] == CNPJ_A and validas[0]["nome"] == "Loja Um"
    assert validas[0]["tipo"] == "loja" and validas[0]["vende"] == "S" and validas[0]["ativo"] == "S"
    assert validas[0]["enquadramento_imunidade"] is None


def test_cnpj_sem_zeros_a_esquerda_do_excel():
    ok = validar(DATASETS["estabelecimentos"], [{"cnpj": "1234567800019", "nome": "x", "tipo": "loja", "vende": "S"}])
    assert ok[1] != []  # 13 dígitos com DV errado
    # CNPJ com zero à esquerda perdido pelo Excel volta a 14 dígitos
    assert cnpj_valido("04252011000110")
    validas, erros = validar(DATASETS["estabelecimentos"], [{"cnpj": "4252011000110", "nome": "x", "tipo": "loja", "vende": "S"}])
    assert erros == [] and validas[0]["cnpj"] == "04252011000110"


def test_erros_citam_linha_e_coluna():
    erros = so_erros("estabelecimentos", [
        {"cnpj": CNPJ_A, "nome": "A", "tipo": "loja", "vende": "S"},
        {"cnpj": "12345678000196", "nome": "", "tipo": "banca", "vende": "talvez"},
    ])
    colunas = {(e.linha, e.coluna) for e in erros}
    assert colunas == {(3, "cnpj"), (3, "nome"), (3, "tipo"), (3, "vende")}
    assert all("CNPJ" in e.mensagem for e in erros if e.coluna == "cnpj")


def test_estabelecimento_duplicado():
    erros = so_erros("estabelecimentos", [
        {"cnpj": CNPJ_A, "nome": "A", "tipo": "loja", "vende": "S"},
        {"cnpj": CNPJ_A, "nome": "B", "tipo": "loja", "vende": "S"},
    ])
    assert [(e.linha, e.coluna) for e in erros] == [(3, "cnpj")] and "duplicad" in erros[0].mensagem


@pytest.mark.parametrize("texto,centavos", [("1500.75", 150075), ("1.500,75", 150075), ("R$ 10,00", 1000),
                                             ("0", 0), ("1000", 100000), (" 2,5 ", 250)])
def test_dinheiro_formatos(texto, centavos):
    v, e = validar(DATASETS["operacoes_saida"], [{"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": texto}])
    assert e == [] and v[0]["valor_bruto"] == centavos and v[0]["desconto"] == 0 and v[0]["icms"] == 0


@pytest.mark.parametrize("texto", ["abc", "-5", "1,234", "1e400", "nan", "", "1.2.3,4"])
def test_dinheiro_invalido(texto):
    e = so_erros("operacoes_saida", [{"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": texto}])
    assert [x.coluna for x in e] == ["valor_bruto"]


@pytest.mark.parametrize("texto,norm", [("2026-11", "2026-11"), ("11/2026", "2026-11"), ("2026-1", None),
                                         ("2026-13", None), ("1999-01", None), ("novembro", None)])
def test_competencia(texto, norm):
    v, e = validar(DATASETS["operacoes_saida"], [{"cnpj": CNPJ_A, "competencia": texto, "natureza": "livro", "valor_bruto": "1"}])
    if norm:
        assert e == [] and v[0]["competencia"] == norm
    else:
        assert [x.coluna for x in e] == ["competencia"]


def test_vocabulario_de_natureza_e_categoria_e_regime():
    base = {"cnpj": CNPJ_A, "competencia": "2026-11", "valor": "1", "valor_bruto": "1"}
    assert so_erros("operacoes_saida", [{**base, "natureza": "dizimo"}])[0].coluna == "natureza"
    assert so_erros("compras_creditaveis", [{**base, "categoria": "pessoal"}])[0].coluna == "categoria"
    assert so_erros("compras_creditaveis", [{**base, "categoria": "livro", "fornecedor_regime": "lucro"}])[0].coluna == "fornecedor_regime"
    v, e = validar(DATASETS["compras_creditaveis"], [{**base, "categoria": "bem_servico_comum"}])
    assert e == [] and v[0]["fornecedor_regime"] == "desconhecido" and v[0]["fornecedor_cnpj"] is None


def test_operacoes_duplicadas_na_mesma_chave():
    linha = {"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": "1"}
    erros = so_erros("operacoes_saida", [linha, dict(linha)])
    assert len(erros) == 1 and erros[0].linha == 3


def test_lancamentos_cnpj_opcional_e_tipo():
    v, e = validar(DATASETS["lancamentos_cbs"], [{"competencia": "2026-11", "tipo": "pagamento", "valor": "10,00"}])
    assert e == [] and v[0]["cnpj"] is None and v[0]["valor"] == 1000
    assert so_erros("lancamentos_cbs", [{"competencia": "2026-11", "tipo": "multa", "valor": "1"}])[0].coluna == "tipo"


def test_cabecalho_com_coluna_obrigatoria_ausente():
    erros = verificar_cabecalho(DATASETS["operacoes_saida"], ["cnpj", "competencia", "valor_bruto"])
    assert len(erros) == 1 and "natureza" in erros[0].mensagem and erros[0].linha == 1
    assert verificar_cabecalho(DATASETS["operacoes_saida"], ["CNPJ", " Competencia ", "NATUREZA", "valor_bruto", "extra"]) == []


def test_texto_enorme_e_rejeitado():
    e = so_erros("estabelecimentos", [{"cnpj": CNPJ_A, "nome": "x" * 500, "tipo": "loja", "vende": "S"}])
    assert [x.coluna for x in e] == ["nome"]


def test_linha_com_mais_celulas_que_o_cabecalho_e_erro():
    # "1500,75" digitado em CSV separado por vírgula vira duas células
    linha = {"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": "1500", "__excesso__": 3}
    erros = so_erros("operacoes_saida", [linha])
    assert len(erros) == 1 and erros[0].linha == 2 and "mais colunas" in erros[0].mensagem and "';'" in erros[0].mensagem


def test_cnpj_de_outra_raiz_e_erro_quando_a_raiz_e_conhecida():
    linhas = [{"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": "1"}]
    assert validar(DATASETS["operacoes_saida"], linhas, raiz="12345678")[1] == []
    erros = validar(DATASETS["operacoes_saida"], linhas, raiz="87654321")[1]
    assert [e.coluna for e in erros] == ["cnpj"] and "outra raiz" in erros[0].mensagem


def test_fornecedor_de_outra_raiz_e_livre():
    linhas = [{"cnpj": CNPJ_A, "competencia": "2026-11", "categoria": "livro", "valor": "1", "fornecedor_cnpj": "04252011000110"}]
    assert validar(DATASETS["compras_creditaveis"], linhas, raiz="12345678")[1] == []


def test_cnpj_alfanumerico_com_dv_valido():
    base = "AB12CD34000E"
    cnpj = base + calcular_dv(base)
    assert cnpj_valido(cnpj) and not cnpj_valido(base + "00")
    validas, erros = validar(DATASETS["estabelecimentos"], [{"cnpj": cnpj.lower(), "nome": "x", "tipo": "loja", "vende": "S"}])
    assert erros == [] and validas[0]["cnpj"] == cnpj


@pytest.mark.parametrize("texto", ["1E+3", "\u0661\u0662", "1_000", "0x10", "+5"])
def test_dinheiro_recusa_notacao_cientifica_e_outros_alfabetos(texto):
    assert so_erros("operacoes_saida", [{"cnpj": CNPJ_A, "competencia": "2026-11", "natureza": "livro", "valor_bruto": texto}])


@pytest.mark.parametrize("valor", ["educação", "EDUCACAO", "Educacao "])
def test_vocabulario_ignora_acento_e_caixa(valor):
    v, e = validar(DATASETS["estabelecimentos"], [{"cnpj": CNPJ_A, "nome": "x", "tipo": "escola", "vende": "N", "enquadramento_imunidade": valor}])
    assert e == [] and v[0]["enquadramento_imunidade"] == "educacao"
    v2, e2 = validar(DATASETS["lancamentos_cbs"], [{"competencia": "2026-11", "tipo": "Débito", "valor": "1"}])
    assert e2 == [] and v2[0]["tipo"] == "debito"


def test_cabecalho_com_colunas_repetidas_apos_normalizar():
    erros = verificar_cabecalho(DATASETS["operacoes_saida"], ["CNPJ", "cnpj", "competencia", "natureza", "valor_bruto"])
    assert len(erros) == 1 and "repetid" in erros[0].mensagem

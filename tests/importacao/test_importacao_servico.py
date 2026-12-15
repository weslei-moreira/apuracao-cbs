import pytest

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.esquemas import calcular_dv
from apuracao_cbs.importacao.servico import (
    ConflitoImportacao,
    ImportacaoInvalida,
    ServicoImportacao,
)

RAIZ = "12345678"
LOJA1, LOJA2 = "12345678000195", "12345678000276"
CAB_OPS = ["cnpj", "competencia", "natureza", "valor_bruto"]


@pytest.fixture
def svc(tmp_path):
    return ServicoImportacao(Banco(tmp_path / "dados.db"))


def ops(competencia, valor="100,00", cnpj=LOJA1, natureza="livro"):
    return {"cnpj": cnpj, "competencia": competencia, "natureza": natureza, "valor_bruto": valor}


def test_importar_estabelecimentos_e_ler(svc):
    r = svc.importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"],
                     [{"cnpj": LOJA1, "nome": "Loja", "tipo": "loja", "vende": "s"}], "est.csv", RAIZ)
    assert r.inseridas == 1 and r.substituidas == 0
    linhas = svc.ler("estabelecimentos", RAIZ)
    assert linhas[0]["cnpj"] == LOJA1 and linhas[0]["vende"] == "S" and linhas[0]["ativo"] == "S"


def test_erros_nao_gravam_nada(svc):
    with pytest.raises(ImportacaoInvalida) as info:
        svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11"), ops("2026-13")], "ops.csv", RAIZ)
    assert info.value.erros[0].linha == 3 and info.value.erros[0].coluna == "competencia"
    assert svc.ler("operacoes_saida", RAIZ) == [] and svc.historico(RAIZ) == []


def test_cabecalho_incompleto_nao_grava(svc):
    with pytest.raises(ImportacaoInvalida) as info:
        svc.importar("operacoes_saida", ["cnpj", "competencia"], [{"cnpj": LOJA1, "competencia": "2026-11"}], "x.csv", RAIZ)
    assert "natureza" in info.value.erros[0].mensagem and svc.ler("operacoes_saida", RAIZ) == []


def test_reimportar_o_mesmo_mes_exige_confirmacao(svc):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-10"), ops("2026-11")], "a.csv", RAIZ)
    with pytest.raises(ConflitoImportacao) as info:
        svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", "999,00")], "b.csv", RAIZ)
    assert info.value.competencias == ["2026-11"]
    assert {l["valor_bruto"] for l in svc.ler("operacoes_saida", RAIZ)} == {10000}  # nada mudou
    r = svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", "999,00")], "b.csv", RAIZ, substituir=True)
    assert (r.inseridas, r.substituidas) == (1, 1)
    por_mes = {l["competencia"]: l["valor_bruto"] for l in svc.ler("operacoes_saida", RAIZ)}
    assert por_mes == {"2026-10": 10000, "2026-11": 99900}


def test_previa_informa_conflito_sem_gravar(svc):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11")], "a.csv", RAIZ)
    p = svc.previa("operacoes_saida", CAB_OPS, [ops("2026-11"), ops("2026-12", cnpj=LOJA2)], RAIZ)
    assert p.validas == 2 and p.erros == [] and p.competencias_existentes == ["2026-11"]
    assert len(svc.ler("operacoes_saida", RAIZ)) == 1


def test_falha_no_meio_desfaz_tudo(svc, monkeypatch):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", "1,00")], "a.csv", RAIZ)

    def quebrar(*args, **kwargs):
        raise RuntimeError("falha simulada")

    monkeypatch.setattr(ServicoImportacao, "_inserir", quebrar)
    with pytest.raises(RuntimeError):
        svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", "2,00")], "b.csv", RAIZ, substituir=True)
    monkeypatch.undo()
    assert [l["valor_bruto"] for l in svc.ler("operacoes_saida", RAIZ)] == [100]
    assert len(svc.historico(RAIZ)) == 1


OUTRA = "87654321"
LOJA_OUTRA = OUTRA + "0001" + calcular_dv(OUTRA + "0001")


def test_raizes_diferentes_nao_conflitam(svc):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11")], "a.csv", RAIZ)
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", cnpj=LOJA_OUTRA)], "a.csv", OUTRA)  # sem conflito
    assert len(svc.ler("operacoes_saida", RAIZ)) == 1 and len(svc.ler("operacoes_saida", OUTRA)) == 1


def test_cnpj_de_outra_raiz_e_erro_e_nao_grava(svc):
    with pytest.raises(ImportacaoInvalida) as info:
        svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11"), ops("2026-11", cnpj=LOJA_OUTRA, natureza="aluguel_imune")], "a.csv", RAIZ)
    assert info.value.erros[0].coluna == "cnpj" and "outra raiz" in info.value.erros[0].mensagem
    assert svc.ler("operacoes_saida", RAIZ) == []


def test_arquivo_sem_linhas_de_dados_e_recusado(svc):
    with pytest.raises(ImportacaoInvalida) as info:
        svc.importar("operacoes_saida", CAB_OPS, [], "vazio.csv", RAIZ)
    assert "sem linhas" in info.value.erros[0].mensagem and svc.historico(RAIZ) == []


def test_lote_e_tudo_ou_nada_mesmo_com_falha_na_segunda_tabela(svc, monkeypatch):
    lote = {
        "estabelecimentos": (["cnpj", "nome", "tipo", "vende"], [{"cnpj": LOJA1, "nome": "L", "tipo": "loja", "vende": "S"}]),
        "operacoes_saida": (CAB_OPS, [ops("2026-11")]),
    }
    original = ServicoImportacao._inserir.__func__ if hasattr(ServicoImportacao._inserir, "__func__") else ServicoImportacao._inserir
    chamadas = {"n": 0}

    def segunda_falha(con, d, validas, importacao_id, raiz):
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise RuntimeError("disco cheio")
        return original(con, d, validas, importacao_id, raiz)

    monkeypatch.setattr(ServicoImportacao, "_inserir", staticmethod(segunda_falha))
    with pytest.raises(RuntimeError):
        svc.importar_lote(lote, "contabilidade.xlsx", RAIZ)
    monkeypatch.undo()
    assert svc.contagens(RAIZ) == {n: 0 for n in svc.contagens(RAIZ)} and svc.historico(RAIZ) == []


def test_lote_com_conflito_em_uma_tabela_nao_grava_as_outras(svc):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11")], "a.csv", RAIZ)
    lote = {
        "estabelecimentos": (["cnpj", "nome", "tipo", "vende"], [{"cnpj": LOJA1, "nome": "L", "tipo": "loja", "vende": "S"}]),
        "operacoes_saida": (CAB_OPS, [ops("2026-11", "5,00")]),
    }
    with pytest.raises(ConflitoImportacao):
        svc.importar_lote(lote, "b.xlsx", RAIZ)
    assert svc.contagens(RAIZ)["estabelecimentos"] == 0
    r = svc.importar_lote(lote, "b.xlsx", RAIZ, substituir=True)
    assert r.inseridas == 2 and r.substituidas == 1


def test_historico_e_contagens(svc):
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11")], "vendas.csv", RAIZ)
    svc.importar("operacoes_saida", CAB_OPS, [ops("2026-11", "5,00")], "vendas2.csv", RAIZ, substituir=True)
    h = svc.historico(RAIZ)
    assert [x.arquivo for x in h] == ["vendas2.csv", "vendas.csv"]
    assert h[0].substituiu is True and h[0].linhas == 1 and h[0].dataset == "operacoes_saida"
    assert svc.contagens(RAIZ)["operacoes_saida"] == 1


def test_estabelecimentos_atualiza_pelo_cnpj(svc):
    cab = ["cnpj", "nome", "tipo", "vende"]
    svc.importar("estabelecimentos", cab, [{"cnpj": LOJA1, "nome": "Antes", "tipo": "loja", "vende": "S"}], "a.csv", RAIZ)
    r = svc.importar("estabelecimentos", cab, [{"cnpj": LOJA1, "nome": "Depois", "tipo": "igreja", "vende": "N"}], "b.csv", RAIZ)
    assert r.substituidas == 1
    assert [(l["nome"], l["vende"]) for l in svc.ler("estabelecimentos", RAIZ)] == [("Depois", "N")]


def test_lancamento_sem_cnpj_e_dataset_desconhecido(svc):
    svc.importar("lancamentos_cbs", ["competencia", "tipo", "valor"],
                 [{"competencia": "11/2026", "tipo": "pagamento", "valor": "10,00"}], "l.csv", RAIZ)
    assert svc.ler("lancamentos_cbs", RAIZ)[0]["cnpj"] is None
    with pytest.raises(ValueError):
        svc.ler("usuarios; DROP TABLE x", RAIZ)
    with pytest.raises(ValueError):
        svc.importar("inexistente", [], [], "x", RAIZ)


def test_atualizar_estabelecimento(svc):
    cab = ["cnpj", "nome", "tipo", "vende"]
    svc.importar("estabelecimentos", cab, [{"cnpj": LOJA1, "nome": "Antes", "tipo": "loja", "vende": "S"}], "a.csv", RAIZ)
    erros = svc.atualizar_estabelecimento(RAIZ, LOJA1, {"nome": " Depois ", "tipo": "Igreja", "vende": "n",
                                                       "enquadramento_imunidade": "Religiosa", "ativo": "S"})
    assert erros == []
    (linha,) = svc.ler("estabelecimentos", RAIZ)
    assert (linha["nome"], linha["tipo"], linha["vende"], linha["enquadramento_imunidade"]) == ("Depois", "igreja", "N", "religiosa")


def test_atualizar_estabelecimento_invalido_nao_altera(svc):
    cab = ["cnpj", "nome", "tipo", "vende"]
    svc.importar("estabelecimentos", cab, [{"cnpj": LOJA1, "nome": "Antes", "tipo": "loja", "vende": "S"}], "a.csv", RAIZ)
    erros = svc.atualizar_estabelecimento(RAIZ, LOJA1, {"nome": "", "tipo": "banca", "vende": "talvez"})
    assert {e.coluna for e in erros} == {"nome", "tipo", "vende"}
    assert svc.ler("estabelecimentos", RAIZ)[0]["nome"] == "Antes"


def test_atualizar_estabelecimento_inexistente_ou_de_outra_raiz(svc):
    cab = ["cnpj", "nome", "tipo", "vende"]
    svc.importar("estabelecimentos", cab, [{"cnpj": LOJA1, "nome": "Antes", "tipo": "loja", "vende": "S"}], "a.csv", RAIZ)
    erros = svc.atualizar_estabelecimento("87654321", LOJA1, {"nome": "x", "tipo": "loja", "vende": "S"})
    assert erros and "outra raiz" in erros[0].mensagem
    with pytest.raises(LookupError):
        svc.atualizar_estabelecimento(RAIZ, LOJA2, {"nome": "x", "tipo": "loja", "vende": "S"})

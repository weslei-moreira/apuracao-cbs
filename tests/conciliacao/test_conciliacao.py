import pytest

from apuracao_cbs.conciliacao.atribuicao import debitos_por_filial
from apuracao_cbs.conciliacao.conciliar import conciliar
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.recebido.ingestao import Recebido
from falso.exemplos import credito_valido, debito_valido, pagamento_valido

RAIZ = "12345678"
AMB = "prr-apuracao-cbs"
LOJA1, LOJA2, IGREJA = "12345678000276", "12345678000357", "12345678000195"


def cnpj_ok(base12):
    from apuracao_cbs.importacao.esquemas import calcular_dv

    return base12 + calcular_dv(base12)


LOJA1 = cnpj_ok("123456780002")
LOJA2 = cnpj_ok("123456780003")
IGREJA = cnpj_ok("123456780001")
OUTRA_RAIZ = cnpj_ok("987654320001")
NAO_CADASTRADA = cnpj_ok("123456780009")


def chave(cnpj, n=1):
    return "35" + "2611" + cnpj + "55" + "001" + f"{n:09d}" + "1" + "12345678" + "0"


@pytest.fixture
def mundo(tmp_path):
    banco = Banco(tmp_path / "dados.db")
    return banco, Recebido(banco, AMB), ServicoImportacao(banco)


def deb(itens, pa="11/2026"):
    d = debito_valido()
    d["apuracao"] = [{"pa": pa, "debitos": [
        {"origem": 0, "documento": doc, "chave": ch, "emissao": "2026-11-10T09:00:00Z",
         "registro": "2026-11-10T09:05:00Z", "atualizacao": "2026-11-10T09:05:00Z",
         "cbs": {"apurado": valor, "saldoDevedor": saldo}} for ch, doc, valor, saldo in itens]}]
    return d


def cadastrar(svc, *cnpjs):
    svc.importar("estabelecimentos", ["cnpj", "nome", "tipo", "vende"],
                 [{"cnpj": c, "nome": f"Unidade {i}", "tipo": "loja", "vende": "S"} for i, c in enumerate(cnpjs)],
                 "est.csv", RAIZ)


def lancar(svc, linhas):
    svc.importar("lancamentos_cbs", ["competencia", "tipo", "valor", "cnpj"],
                 [{"competencia": c, "tipo": t, "valor": v, "cnpj": n} for c, t, v, n in linhas], "l.csv", RAIZ, substituir=True)


# ---------------- atribuição ----------------
def test_debitos_por_filial_agrupa_pelo_emitente_da_chave(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1, LOJA2)
    rec.ingerir("debitos", RAIZ, deb([
        (chave(LOJA1, 1), 55, 10.0, 10.0), (chave(LOJA1, 2), 65, 5.5, 5.5), (chave(LOJA2, 3), 55, 20.0, 15.0),
    ]))
    linhas = {(l.destino, l.competencia): l for l in debitos_por_filial(banco, RAIZ, AMB)}
    assert linhas[(LOJA1, "2026-11")].apurado == 1550 and linhas[(LOJA1, "2026-11")].documentos == 2
    assert linhas[(LOJA2, "2026-11")].apurado == 2000 and linhas[(LOJA2, "2026-11")].saldo_devedor == 1500
    assert all(l.categoria == "filial" for l in linhas.values())


def test_categorias_nao_atribuidas_nunca_somem(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1)
    rec.ingerir("debitos", RAIZ, deb([
        (chave(LOJA1), 55, 1.0, 1.0),
        (chave(NAO_CADASTRADA), 55, 2.0, 2.0),
        (chave(OUTRA_RAIZ), 55, 3.0, 3.0),
        ("NFSE-NACIONAL-50-POSICOES", 91, 4.0, 4.0),
    ]))
    por_categoria = {l.categoria: l for l in debitos_por_filial(banco, RAIZ, AMB)}
    assert set(por_categoria) == {"filial", "nao_cadastrada", "outra_raiz", "sem_chave_44"}
    assert por_categoria["nao_cadastrada"].destino == NAO_CADASTRADA and por_categoria["nao_cadastrada"].apurado == 200
    assert por_categoria["outra_raiz"].apurado == 300 and por_categoria["sem_chave_44"].apurado == 400
    total = sum(l.apurado for l in debitos_por_filial(banco, RAIZ, AMB))
    assert total == 1000  # nada se perde na distribuição


# ---------------- conciliação ----------------
def resumo(c):
    return {(l.competencia, l.tema): l for l in c.resumo}


def test_confere_quando_api_e_contabilidade_batem(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1)
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.5, 10.5)]))
    lancar(svc, [("2026-11", "debito", "10,50", LOJA1)])
    l = resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "debitos")]
    assert (l.api, l.contabilidade, l.diferenca, l.situacao) == (1050, 1050, 0, "confere")


def test_diferenca_e_tolerancia(mundo):
    banco, rec, svc = mundo
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.00, 10.00)]))
    lancar(svc, [("2026-11", "debito", "10,01", None)])
    assert resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "debitos")].situacao == "confere"  # 1 centavo
    assert resumo(conciliar(banco, RAIZ, AMB, tolerancia_centavos=0))[("2026-11", "debitos")].situacao == "diferenca"
    lancar(svc, [("2026-11", "debito", "12,00", None)])
    l = resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "debitos")]
    assert l.situacao == "diferenca" and l.diferenca == 200 and l.contabilidade == 1200


def test_so_na_receita_e_so_na_contabilidade(mundo):
    banco, rec, svc = mundo
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 7.0, 7.0)], pa="10/2026"))
    lancar(svc, [("2026-12", "pagamento", "5,00", None)])
    r = resumo(conciliar(banco, RAIZ, AMB))
    assert r[("2026-10", "debitos")].situacao == "so_receita"
    assert r[("2026-12", "pagamentos")].situacao == "so_contabilidade"


def test_creditos_base_apropriado_ou_apurado(mundo):
    banco, rec, svc = mundo
    rec.ingerir("creditos", RAIZ, credito_valido())  # apurado 50, apropriado 40
    lancar(svc, [("2026-11", "credito", "40,00", None)])
    assert resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "creditos")].situacao == "confere"
    outra = resumo(conciliar(banco, RAIZ, AMB, base_credito="apurado"))[("2026-11", "creditos")]
    assert outra.api == 5000 and outra.situacao == "diferenca"
    with pytest.raises(ValueError):
        conciliar(banco, RAIZ, AMB, base_credito="outra")


def test_pagamentos_pcont_contra_contabilidade_e_rad_so_informativo(mundo):
    banco, rec, svc = mundo
    rec.ingerir("pagamentos", RAIZ, pagamento_valido())  # PCONT total 103,75; RAD 20,00
    lancar(svc, [("2026-11", "pagamento", "103,75", None)])
    r = resumo(conciliar(banco, RAIZ, AMB))
    assert r[("2026-11", "pagamentos")].situacao == "confere" and r[("2026-11", "pagamentos")].api == 10375
    assert r[("2026-11", "pagamentos_adquirentes")].situacao == "informativo" and r[("2026-11", "pagamentos_adquirentes")].api == 2000


def test_por_filial_compara_so_onde_a_contabilidade_tem_cnpj(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1, LOJA2)
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.0, 10.0), (chave(LOJA2, 2), 55, 20.0, 20.0)]))
    lancar(svc, [("2026-11", "debito", "10,00", LOJA1), ("2026-11", "debito", "15,00", LOJA2), ("2026-11", "debito", "3,00", None)])
    filiais = {(l.destino, l.competencia): l for l in conciliar(banco, RAIZ, AMB).por_filial}
    assert filiais[(LOJA1, "2026-11")].situacao == "confere"
    assert filiais[(LOJA2, "2026-11")].situacao == "diferenca" and filiais[(LOJA2, "2026-11")].diferenca == -500
    assert filiais[("sem_cnpj", "2026-11")].contabilidade == 300 and filiais[("sem_cnpj", "2026-11")].api == 0


def test_raizes_nao_se_misturam(mundo):
    banco, rec, svc = mundo
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.0, 10.0)]))
    assert conciliar(banco, "87654321", AMB).resumo == [] and debitos_por_filial(banco, "87654321", AMB) == []


def test_ambientes_nao_se_misturam_na_conciliacao(mundo):
    banco, rec, svc = mundo
    Recebido(banco, "apuracao-cbs").ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 99.0, 99.0)]))
    assert conciliar(banco, RAIZ, AMB).resumo == [] and debitos_por_filial(banco, RAIZ, AMB) == []
    assert conciliar(banco, RAIZ, "apuracao-cbs").resumo[0].api == 9900


def test_estorno_aparece_como_linha_informativa(mundo):
    banco, rec, svc = mundo
    lancar(svc, [("2026-11", "estorno", "7,00", None)])
    l = resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "estornos")]
    assert l.contabilidade == 700 and l.situacao == "informativo"


def test_recolhimentos_feitos_como_adquirente_sao_informativos(mundo):
    from falso.exemplos import recolhimento_valido

    banco, rec, svc = mundo
    rec.ingerir("recolhimentos", RAIZ, recolhimento_valido())
    l = resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "recolhimentos_proprios")]
    assert l.api == 1500 and l.situacao == "informativo"


def test_filial_vira_parcial_quando_ha_debito_sem_filial_identificavel_no_mes(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1)
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.0, 10.0), ("NFSE-50-POSICOES", 91, 5.0, 5.0)]))
    lancar(svc, [("2026-11", "debito", "15,00", LOJA1)])  # a contabilidade lançou tudo na filial
    filiais = {(l.destino, l.competencia): l for l in conciliar(banco, RAIZ, AMB).por_filial}
    assert filiais[(LOJA1, "2026-11")].situacao == "parcial" and filiais[(LOJA1, "2026-11")].diferenca == 500
    assert filiais[("sem_atribuicao", "2026-11")].situacao == "informativo"
    # o resumo mensal continua exato
    assert resumo(conciliar(banco, RAIZ, AMB))[("2026-11", "debitos")].situacao == "confere"


def chave_nfse(cnpj):
    return "3521100" + "1" + "2" + cnpj.ljust(14, "0") + "0000000000001" + "2611" + "00001" + "1234" + "7"


def test_nfse_com_cnpj_da_filial_deixa_de_gerar_diferenca_possivel(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1)
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.0, 10.0), (chave_nfse(LOJA1), 91, 5.0, 5.0)]))
    lancar(svc, [("2026-11", "debito", "15,00", LOJA1)])
    filiais = {(l.destino, l.competencia): l for l in conciliar(banco, RAIZ, AMB).por_filial}
    assert filiais[(LOJA1, "2026-11")].situacao == "confere" and filiais[(LOJA1, "2026-11")].api == 1500
    assert ("sem_atribuicao", "2026-11") not in filiais


def test_filial_sem_debito_sem_filial_continua_diferenca(mundo):
    banco, rec, svc = mundo
    cadastrar(svc, LOJA1)
    rec.ingerir("debitos", RAIZ, deb([(chave(LOJA1), 55, 10.0, 10.0)]))
    lancar(svc, [("2026-11", "debito", "15,00", LOJA1)])
    filiais = {(l.destino, l.competencia): l for l in conciliar(banco, RAIZ, AMB).por_filial}
    assert filiais[(LOJA1, "2026-11")].situacao == "diferenca"

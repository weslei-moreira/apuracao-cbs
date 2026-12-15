import copy

import pytest

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.recebido.ingestao import ArquivoDeOutraRaiz, Recebido
from falso.exemplos import credito_valido, debito_valido, pagamento_valido, recolhimento_valido

RAIZ = "12345678"
LOJA = "12345678000195"


@pytest.fixture
def rec(tmp_path):
    return Recebido(Banco(tmp_path / "dados.db"))


def debito(chave, apurado=10.5, saldo=10.5, atualizacao="2026-11-10T09:05:00Z", pa="11/2026"):
    d = debito_valido()
    item = d["apuracao"][0]["debitos"][0]
    item.update(chave=chave, atualizacao=atualizacao)
    item["cbs"] = {"apurado": apurado, "saldoDevedor": saldo}
    d["apuracao"][0]["pa"] = pa
    return d


def chave_de(cnpj, numero=1):
    return f"35" + "2611" + cnpj + "55" + "001" + f"{numero:09d}" + "1" + "12345678" + "0"


def test_chave_de_ajuda_tem_44_posicoes():
    assert len(chave_de(LOJA)) == 44


def test_debito_e_gravado_em_centavos_com_emitente(rec):
    r = rec.ingerir("debitos", RAIZ, debito(chave_de(LOJA)))
    assert (r.lidos, r.gravados, r.ignorados) == (1, 1, 0)
    (linha,) = rec.listar("debitos", RAIZ)
    assert linha["emitente"] == LOJA and linha["competencia"] == "2026-11"
    assert linha["apurado"] == 1050 and linha["saldo_devedor"] == 1050 and linha["extinto"] == 0


def test_chave_sem_44_digitos_nao_tem_emitente(rec):
    rec.ingerir("debitos", RAIZ, debito("NFSE-50-POSICOES-X"))
    assert rec.listar("debitos", RAIZ)[0]["emitente"] is None


def test_reingerir_e_idempotente(rec):
    arquivo = debito(chave_de(LOJA))
    rec.ingerir("debitos", RAIZ, arquivo)
    rec.ingerir("debitos", RAIZ, arquivo)
    assert len(rec.listar("debitos", RAIZ)) == 1


def test_atualizacao_mais_nova_vence_e_a_mais_velha_nao(rec):
    chave = chave_de(LOJA)
    rec.ingerir("debitos", RAIZ, debito(chave, 10.0, 10.0, "2026-11-10T09:00:00Z"))
    rec.ingerir("debitos", RAIZ, debito(chave, 20.0, 5.0, "2026-11-12T09:00:00Z"))
    rec.ingerir("debitos", RAIZ, debito(chave, 99.0, 99.0, "2026-11-11T09:00:00Z"))  # velha: ignorada
    (linha,) = rec.listar("debitos", RAIZ)
    assert (linha["apurado"], linha["saldo_devedor"]) == (2000, 500)


def test_mesma_chave_em_pa_diferente_sao_linhas_diferentes(rec):
    rec.ingerir("debitos", RAIZ, debito(chave_de(LOJA), pa="11/2026"))
    rec.ingerir("debitos", RAIZ, debito(chave_de(LOJA), pa="12/2026"))
    assert sorted(l["competencia"] for l in rec.listar("debitos", RAIZ)) == ["2026-11", "2026-12"]


def test_arquivo_de_outra_raiz_e_recusado_sem_gravar(rec):
    arquivo = debito(chave_de(LOJA))
    arquivo["ni"] = "87654321"
    with pytest.raises(ArquivoDeOutraRaiz):
        rec.ingerir("debitos", RAIZ, arquivo)
    assert rec.listar("debitos", RAIZ) == []


def test_item_malformado_e_ignorado_sem_perder_os_outros(rec):
    arquivo = debito(chave_de(LOJA))
    ruim = copy.deepcopy(arquivo["apuracao"][0]["debitos"][0])
    ruim["cbs"] = {"apurado": "abc"}
    ruim["chave"] = chave_de(LOJA, 2)
    arquivo["apuracao"][0]["debitos"].append(ruim)
    r = rec.ingerir("debitos", RAIZ, arquivo)
    assert (r.lidos, r.gravados, r.ignorados) == (2, 1, 1)


def test_credito_guarda_apuracao_e_apropriacao(rec):
    rec.ingerir("creditos", RAIZ, credito_valido())
    (c,) = rec.listar("creditos", RAIZ)
    assert (c["apurado"], c["apropriado"], c["a_apropriar"], c["utilizado"], c["saldo_credor"]) == (5000, 4000, 1000, 3000, 1000)
    assert c["fornecedor"] == "2" * 14 and c["competencia"] == "2026-11"


def test_pagamentos_pcont_e_rad(rec):
    r = rec.ingerir("pagamentos", RAIZ, pagamento_valido())
    assert r.gravados == 2
    por_tipo = {l["tipo"]: l for l in rec.listar("pagamentos", RAIZ)}
    assert por_tipo[2]["total"] == 10375 and por_tipo[2]["competencia"] == "2026-11" and por_tipo[2]["data_arrecadacao"] == "2026-12-10"
    assert por_tipo[1]["total"] == 2000 and por_tipo[1]["chave_dfe"] == "3" * 44
    rec.ingerir("pagamentos", RAIZ, pagamento_valido())
    assert len(rec.listar("pagamentos", RAIZ)) == 2  # idempotente


def test_recolhimentos(rec):
    rec.ingerir("recolhimentos", RAIZ, recolhimento_valido())
    (l,) = rec.listar("recolhimentos", RAIZ)
    assert (l["ni_fornecedor"], l["principal"], l["total"], l["competencia"]) == ("98765432000110", 1500, 1500, "2026-11")


def test_api_desconhecida(rec):
    with pytest.raises(ValueError):
        rec.ingerir("pcont", RAIZ, {})

from datetime import datetime, timedelta, timezone

import pytest

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.config.configuracao import Ambiente, Configuracao
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes
from apuracao_cbs.jobs.servico import ServicoConsultas
from apuracao_cbs.recebido.ingestao import Recebido
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from falso.exemplos import credito_valido, debito_valido, pagamento_valido

BRASILIA = timezone(timedelta(hours=-3))
RAIZ = "12345678"


@pytest.fixture
def ambiente(tmp_path, receita):
    config = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base=RAIZ)
    t = receita.transporte()
    cliente = ClienteReceita(config, GerenteToken(Credenciais("id-teste", "segredo-teste"), t), t)
    banco = Banco(tmp_path / "dados.db")
    rec = Recebido(banco, config.ambiente.value)
    svc = ServicoConsultas(config, cliente, RepositorioSolicitacoes(banco), ArmazemArquivos(tmp_path),
                           lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA), recebido=rec)
    return svc, rec, receita


def test_download_concluido_ja_alimenta_as_tabelas(ambiente):
    svc, rec, receita = ambiente
    s = svc.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    svc.atualizar(s.id)
    assert len(rec.listar("debitos", RAIZ)) == 1


def test_arquivo_de_outra_raiz_nao_quebra_o_download_e_avisa(ambiente):
    svc, rec, receita = ambiente
    s = svc.abrir("debitos")
    arquivo = debito_valido(s.tiquete)
    arquivo["ni"] = "87654321"
    receita.concluir(s.tiquete, arquivo)
    atualizada = svc.atualizar(s.id)
    assert atualizada.arquivo and "raiz" in (atualizada.avisos or "")
    assert rec.listar("debitos", RAIZ) == []


def test_reprocessar_reconstroi_a_partir_dos_arquivos_guardados(ambiente):
    svc, rec, receita = ambiente
    for api, fabricar in (("debitos", debito_valido), ("creditos", credito_valido), ("pagamentos", pagamento_valido)):
        s = svc.abrir(api)
        receita.concluir(s.tiquete, fabricar(s.tiquete))
        svc.atualizar(s.id)
    from contextlib import closing

    with closing(rec._banco.conectar()) as con, con:
        for t in ("rf_debitos", "rf_creditos", "rf_pagamentos"):
            con.execute(f"DELETE FROM {t}")
    assert rec.listar("debitos", RAIZ) == []
    resumo = svc.reprocessar()
    assert resumo.gravados >= 4 and resumo.ignorados == 0
    assert len(rec.listar("debitos", RAIZ)) == 1 and len(rec.listar("creditos", RAIZ)) == 1
    assert len(rec.listar("pagamentos", RAIZ)) == 2


def test_reprocessar_aplica_os_arquivos_do_mais_antigo_para_o_mais_novo(ambiente):
    svc, rec, receita = ambiente
    a = svc.abrir("debitos")
    b = svc.abrir("debitos")
    velho, novo = debito_valido(a.tiquete), debito_valido(b.tiquete)
    velho["apuracao"][0]["debitos"][0]["cbs"] = {"apurado": 1.0, "saldoDevedor": 1.0}
    novo["apuracao"][0]["debitos"][0]["cbs"] = {"apurado": 2.0, "saldoDevedor": 2.0}
    novo["apuracao"][0]["debitos"][0]["atualizacao"] = "2026-11-20T09:00:00Z"
    receita.concluir(a.tiquete, velho)
    receita.concluir(b.tiquete, novo)
    svc.atualizar(a.id)
    svc.atualizar(b.id)
    svc.reprocessar()
    assert rec.listar("debitos", RAIZ)[0]["apurado"] == 200


def test_itens_ignorados_geram_aviso_na_solicitacao(ambiente):
    svc, rec, receita = ambiente
    s = svc.abrir("debitos")
    arquivo = debito_valido(s.tiquete)
    arquivo["apuracao"][0]["debitos"].append({"chave": "x", "cbs": {"apurado": "abc"}})
    receita.concluir(s.tiquete, arquivo)
    atualizada = svc.atualizar(s.id)
    assert "não puderam ser lidos" in (atualizada.avisos or "") and len(rec.listar("debitos", RAIZ)) == 1


def test_reprocessar_limpa_o_que_nao_esta_mais_nos_arquivos(ambiente):
    svc, rec, receita = ambiente
    s = svc.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    svc.atualizar(s.id)
    outro = debito_valido()
    outro["apuracao"][0]["debitos"][0]["chave"] = "9" * 44
    rec.ingerir("debitos", RAIZ, outro)  # resíduo que não vem de nenhum arquivo guardado
    assert len(rec.listar("debitos", RAIZ)) == 2
    svc.reprocessar()
    assert len(rec.listar("debitos", RAIZ)) == 1


def test_reprocessar_com_json_que_nao_e_objeto_nao_quebra(ambiente, tmp_path):
    svc, rec, receita = ambiente
    s = svc.abrir("debitos")
    receita.situacoes[s.tiquete] = "CONCLUIDA"
    receita.arquivos_brutos[s.tiquete] = b"[1, 2]"
    svc.atualizar(s.id)
    r = svc.reprocessar()
    assert r.falhas == 1 and rec.listar("debitos", RAIZ) == []

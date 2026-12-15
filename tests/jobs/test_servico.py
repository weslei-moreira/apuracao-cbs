from datetime import datetime, timedelta, timezone

import pytest

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.config.configuracao import Ambiente, Configuracao
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes
from apuracao_cbs.jobs.servico import ServicoConsultas
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.erros import CotaExcedida
from apuracao_cbs.rfb.token import GerenteToken
from falso.exemplos import debito_valido

BRASILIA = timezone(timedelta(hours=-3))
CRED = Credenciais("id-teste", "segredo-teste")


class Relogio:
    def __init__(self):
        self.agora = datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA)

    def __call__(self):
        return self.agora


@pytest.fixture
def relogio():
    return Relogio()


@pytest.fixture
def servico(tmp_path, receita, relogio):
    config = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base="12345678")
    transporte = receita.transporte()
    cliente = ClienteReceita(config, GerenteToken(CRED, transporte), transporte)
    repo = RepositorioSolicitacoes(Banco(tmp_path / "dados.db"))
    return ServicoConsultas(config, cliente, repo, ArmazemArquivos(tmp_path), relogio)


def test_abrir_grava_solicitacao_e_conta_cota(servico):
    s = servico.abrir("debitos")
    assert s.tiquete.startswith("TQ-") and s.situacao == "PENDENTE"
    cota = servico.cota("debitos")
    assert (cota.usadas, cota.limite, cota.restantes, cota.esgotada) == (1, 4, 3, False)
    assert servico.cota("creditos").restantes == 4


def test_quinta_abertura_nao_chama_a_rede(servico, receita):
    for _ in range(4):
        servico.abrir("debitos")
    with pytest.raises(CotaExcedida):
        servico.abrir("debitos")
    assert receita.consultas_por_api["debitos"] == 4


def test_429_da_receita_marca_esgotada_hoje_e_nao_repete(servico, receita):
    receita.limite_diario = 1
    servico.abrir("debitos")
    with pytest.raises(CotaExcedida):
        servico.abrir("debitos")
    assert servico.cota("debitos").esgotada and servico.cota("debitos").restantes == 0
    with pytest.raises(CotaExcedida):
        servico.abrir("debitos")
    assert receita.consultas_por_api["debitos"] == 2  # a terceira tentativa não saiu da máquina


def test_cota_zera_no_dia_seguinte(servico, relogio):
    for _ in range(4):
        servico.abrir("debitos")
    relogio.agora += timedelta(days=1)
    cota = servico.cota("debitos")
    assert cota.restantes == 4 and not cota.esgotada


def test_atualizar_baixa_valida_e_guarda_arquivo(servico, receita, relogio, tmp_path):
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    atualizada = servico.atualizar(s.id)
    assert atualizada.situacao == "CONCLUIDA"
    assert atualizada.arquivo == f"arquivos/debitos/{s.tiquete}.json"
    assert atualizada.baixada_em == relogio.agora
    assert atualizada.avisos is None
    assert ArmazemArquivos(tmp_path).ler(atualizada.arquivo)["ni"] == "12345678"


def test_atualizar_pendente_so_atualiza_situacao(servico, receita):
    s = servico.abrir("debitos")
    receita.situacoes[s.tiquete] = "EM_PROCESSAMENTO"
    atualizada = servico.atualizar(s.id)
    assert atualizada.situacao == "EM_PROCESSAMENTO" and atualizada.arquivo is None


def test_atualizar_e_idempotente(servico, receita):
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    servico.atualizar(s.id)
    servico.atualizar(s.id)
    downloads = [r for r in receita.requisicoes if r.url.host == "storage.falso"]
    assert len(downloads) == 1


def test_json_invalido_e_guardado_com_aviso(servico, receita, tmp_path):
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, {"qualquer": "coisa"})
    atualizada = servico.atualizar(s.id)
    assert atualizada.arquivo is not None
    assert atualizada.avisos and "tiqueteSolicitacao" in atualizada.avisos
    assert ArmazemArquivos(tmp_path).ler(atualizada.arquivo) == {"qualquer": "coisa"}


def test_url_expirada_marca_arquivo_expirado(servico, receita):
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    del receita.arquivos[s.tiquete]  # a URL assinada passa a responder 404
    atualizada = servico.atualizar(s.id)
    assert atualizada.situacao == "CONCLUIDA" and atualizada.arquivo is None
    assert "arquivo_expirado" in atualizada.avisos


def test_erro_guarda_codigo_e_mensagem(servico, receita):
    s = servico.abrir("debitos")
    receita.situacoes[s.tiquete] = "ERRO"
    atualizada = servico.atualizar(s.id)
    assert atualizada.situacao == "ERRO"
    assert atualizada.codigo_erro == "ERRO" and atualizada.mensagem_erro


def test_url_assinada_nao_aparece_no_banco(servico, receita, tmp_path):
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    servico.atualizar(s.id)
    bruto = (tmp_path / "dados.db").read_bytes()
    assert b"storage.falso" not in bruto
    assert b"segredo-temporario" not in bruto


def test_atualizar_pendentes(servico, receita):
    a = servico.abrir("debitos")
    b = servico.abrir("creditos")
    receita.concluir(a.tiquete, debito_valido(a.tiquete))
    atualizadas = servico.atualizar_pendentes()
    assert {s.tiquete: s.situacao for s in atualizadas} == {a.tiquete: "CONCLUIDA", b.tiquete: "PENDENTE"}


def test_atualizar_id_desconhecido(servico):
    with pytest.raises(LookupError):
        servico.atualizar(999)


def test_avisos_de_rotina(servico, receita, relogio):
    assert servico.avisos_de_rotina() == {
        "debitos": None, "creditos": None, "pagamentos": None, "recolhimentos": None,
    }
    s = servico.abrir("debitos")
    receita.concluir(s.tiquete, debito_valido(s.tiquete))
    servico.atualizar(s.id)
    assert "debitos" not in servico.avisos_de_rotina()
    relogio.agora += timedelta(days=7)
    assert "debitos" not in servico.avisos_de_rotina()
    relogio.agora += timedelta(days=1)
    assert servico.avisos_de_rotina()["debitos"] == 8

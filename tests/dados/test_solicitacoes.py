from datetime import date, datetime, timedelta, timezone

import pytest

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes

BRASILIA = timezone(timedelta(hours=-3))
AMB, CNPJ = "prr-apuracao-cbs", "12345678"


@pytest.fixture
def repo(tmp_path):
    return RepositorioSolicitacoes(Banco(tmp_path / "dados.db"))


def momento(dia=15, hora=10, minuto=0):
    return datetime(2026, 12, dia, hora, minuto, tzinfo=BRASILIA)


def test_criar_e_obter(repo):
    s = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    assert s.situacao == "PENDENTE" and s.arquivo is None and s.baixada_em is None
    assert repo.obter(s.id) == s
    assert repo.obter(999) is None


def test_tiquete_repetido_devolve_o_mesmo(repo):
    a = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    b = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    assert a.id == b.id
    assert len(repo.listar(AMB, CNPJ)) == 1


def test_contar_do_dia_respeita_meia_noite_de_brasilia(repo):
    repo.criar("debitos", AMB, CNPJ, "TQ-1", momento(15, 23, 59))
    repo.criar("debitos", AMB, CNPJ, "TQ-2", momento(16, 0, 1))
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 15)) == 1
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 16)) == 1


def test_dia_e_calculado_em_brasilia_mesmo_com_hora_utc(repo):
    # 02:30 UTC de 16/12 é 23:30 de 15/12 em Brasília
    repo.criar("debitos", AMB, CNPJ, "TQ-1", datetime(2026, 12, 16, 2, 30, tzinfo=timezone.utc))
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 15)) == 1


def test_contagem_separa_api_ambiente_e_cnpj(repo):
    repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    repo.criar("creditos", AMB, CNPJ, "TQ-2", momento())
    repo.criar("debitos", "apuracao-cbs", CNPJ, "TQ-3", momento())
    repo.criar("debitos", AMB, "87654321", "TQ-4", momento())
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 15)) == 1


def test_pendentes_e_atualizar(repo):
    a = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    b = repo.criar("creditos", AMB, CNPJ, "TQ-2", momento())
    repo.atualizar(b.id, situacao="EM_PROCESSAMENTO")
    c = repo.criar("pagamentos", AMB, CNPJ, "TQ-3", momento())
    repo.atualizar(c.id, situacao="CONCLUIDA", arquivo="arquivos/pagamentos/TQ-3.json")
    assert {s.tiquete for s in repo.pendentes(AMB, CNPJ)} == {"TQ-1", "TQ-2"}
    assert repo.atualizar(a.id, situacao="ERRO", codigo_erro="X", mensagem_erro="falhou").codigo_erro == "X"


def test_listar_mais_recentes_primeiro(repo):
    repo.criar("debitos", AMB, CNPJ, "TQ-1", momento(15, 9))
    repo.criar("debitos", AMB, CNPJ, "TQ-2", momento(15, 11))
    assert [s.tiquete for s in repo.listar(AMB, CNPJ)] == ["TQ-2", "TQ-1"]


def test_esgotada_so_vale_no_dia(repo):
    repo.marcar_esgotada("debitos", AMB, CNPJ, date(2026, 12, 15))
    assert repo.esta_esgotada("debitos", AMB, CNPJ, date(2026, 12, 15))
    assert not repo.esta_esgotada("debitos", AMB, CNPJ, date(2026, 12, 16))
    assert not repo.esta_esgotada("creditos", AMB, CNPJ, date(2026, 12, 15))


def test_ultima_concluida(repo):
    assert repo.ultima_concluida("debitos", AMB, CNPJ) is None
    a = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento(10))
    b = repo.criar("debitos", AMB, CNPJ, "TQ-2", momento(12))
    repo.criar("debitos", AMB, CNPJ, "TQ-3", momento(14))  # pendente: não conta
    repo.atualizar(a.id, situacao="CONCLUIDA")
    repo.atualizar(b.id, situacao="CONCLUIDA")
    assert repo.ultima_concluida("debitos", AMB, CNPJ) == momento(12)


def test_banco_persiste_entre_conexoes(tmp_path):
    caminho = tmp_path / "dados.db"
    RepositorioSolicitacoes(Banco(caminho)).criar("debitos", AMB, CNPJ, "TQ-1", momento())
    novo = RepositorioSolicitacoes(Banco(caminho))
    assert [s.tiquete for s in novo.listar(AMB, CNPJ)] == ["TQ-1"]


def test_reservar_respeita_o_limite_com_threads(repo):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        resultados = list(pool.map(lambda _: repo.reservar("debitos", AMB, CNPJ, momento(), 4), range(8)))
    assert sum(r is not None for r in resultados) == 4
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 15)) == 4


def test_reservar_nao_passa_se_esgotada(repo):
    repo.marcar_esgotada("debitos", AMB, CNPJ, date(2026, 12, 15))
    assert repo.reservar("debitos", AMB, CNPJ, momento(), 4) is None


def test_confirmar_liberar_e_incerta(repo):
    a = repo.reservar("debitos", AMB, CNPJ, momento(), 4)
    assert a.situacao == "RESERVADA"
    confirmada = repo.confirmar_reserva(a.id, "TQ-9")
    assert (confirmada.tiquete, confirmada.situacao) == ("TQ-9", "PENDENTE")
    b = repo.reservar("debitos", AMB, CNPJ, momento(), 4)
    repo.liberar(b.id)
    assert repo.obter(b.id) is None
    c = repo.reservar("debitos", AMB, CNPJ, momento(), 4)
    incerta = repo.marcar_incerta(c.id, "sem resposta")
    assert incerta.situacao == "INCERTA" and "sem resposta" in incerta.avisos
    assert repo.contar_do_dia("debitos", AMB, CNPJ, date(2026, 12, 15)) == 2  # confirmada + incerta
    assert repo.pendentes(AMB, CNPJ)[0].tiquete == "TQ-9" and len(repo.pendentes(AMB, CNPJ)) == 1


def test_liberar_so_apaga_reservas(repo):
    s = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    repo.liberar(s.id)
    assert repo.obter(s.id) is not None


def test_concluida_sem_arquivo_volta_a_ser_pendente(repo):
    s = repo.criar("debitos", AMB, CNPJ, "TQ-1", momento())
    repo.atualizar(s.id, situacao="CONCLUIDA")
    assert [x.id for x in repo.pendentes(AMB, CNPJ)] == [s.id]
    repo.atualizar(s.id, avisos="arquivo_expirado: venceu")
    assert repo.pendentes(AMB, CNPJ) == []


def test_banco_antigo_sem_coluna_parametros_e_migrado(tmp_path):
    import sqlite3

    caminho = tmp_path / "antigo.db"
    con = sqlite3.connect(caminho)
    con.executescript(
        """
        CREATE TABLE solicitacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, api TEXT NOT NULL, ambiente TEXT NOT NULL,
            cnpj_base TEXT NOT NULL, tiquete TEXT NOT NULL, aberta_em TEXT NOT NULL, dia TEXT NOT NULL,
            situacao TEXT NOT NULL DEFAULT 'PENDENTE', codigo_erro TEXT, mensagem_erro TEXT,
            arquivo TEXT, baixada_em TEXT, avisos TEXT, UNIQUE (ambiente, tiquete));
        CREATE TABLE esgotadas (api TEXT NOT NULL, ambiente TEXT NOT NULL, cnpj_base TEXT NOT NULL,
            dia TEXT NOT NULL, PRIMARY KEY (api, ambiente, cnpj_base, dia));
        INSERT INTO solicitacoes (api, ambiente, cnpj_base, tiquete, aberta_em, dia)
            VALUES ('debitos', 'prr-apuracao-cbs', '12345678', 'TQ-ANTIGO', '2026-12-15T13:00:00+00:00', '2026-12-15');
        """
    )
    con.commit()
    con.close()
    repo = RepositorioSolicitacoes(Banco(caminho))
    antiga = repo.listar(AMB, CNPJ)[0]
    assert antiga.tiquete == "TQ-ANTIGO" and antiga.parametros is None
    assert repo.criar("pcont", AMB, CNPJ, "TQ-NOVO", momento(), parametros='{"a": 1}').parametros == '{"a": 1}'


def test_pendente_igual_considera_so_pedidos_em_andamento(repo):
    assert not repo.pendente_igual("pcont", AMB, CNPJ, "P")
    s = repo.criar("pcont", AMB, CNPJ, "TQ-1", momento(), parametros="P")
    assert repo.pendente_igual("pcont", AMB, CNPJ, "P")
    assert not repo.pendente_igual("pcont", AMB, CNPJ, "OUTRO")
    assert not repo.pendente_igual("rad", AMB, CNPJ, "P")
    repo.atualizar(s.id, situacao="CONCLUIDA", arquivo="arquivos/pcont/TQ-1.json")
    assert not repo.pendente_igual("pcont", AMB, CNPJ, "P")
    r = repo.reservar("pcont", AMB, CNPJ, momento(), 10_000, parametros="Q")
    assert r.parametros == "Q" and repo.pendente_igual("pcont", AMB, CNPJ, "Q")


def test_concluida_sem_arquivo_ainda_conta_como_pedido_em_andamento(repo):
    s = repo.criar("pcont", AMB, CNPJ, "TQ-1", momento(), parametros="P")
    repo.atualizar(s.id, situacao="CONCLUIDA")
    assert repo.pendente_igual("pcont", AMB, CNPJ, "P")
    repo.atualizar(s.id, arquivo="arquivos/pcont/TQ-1.json")
    assert not repo.pendente_igual("pcont", AMB, CNPJ, "P")


def test_descartar_libera_incerta_e_reservada_mas_nao_o_resto(repo):
    inc = repo.reservar("pcont", AMB, CNPJ, momento(), 10_000, parametros="P")
    repo.marcar_incerta(inc.id, "sem resposta")
    assert repo.descartar(inc.id).situacao == "DESCARTADA"
    assert not repo.pendente_igual("pcont", AMB, CNPJ, "P")
    ok = repo.criar("pcont", AMB, CNPJ, "TQ-2", momento(), parametros="Q")
    assert repo.descartar(ok.id).situacao == "PENDENTE"

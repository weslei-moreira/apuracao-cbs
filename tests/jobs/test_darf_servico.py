from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.config.configuracao import Ambiente, Configuracao
from apuracao_cbs.darf.modelos import Opcao, PedidoPcont, PedidoRad
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import RepositorioSolicitacoes
from apuracao_cbs.jobs.servico import ServicoConsultas
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.erros import CotaExcedida, ErroApuracao, PedidoDuplicado
from apuracao_cbs.rfb.token import GerenteToken
from falso.exemplos import darf_pcont_valido, darf_rad_valido

BRASILIA = timezone(timedelta(hours=-3))
CRED = Credenciais("id-teste", "segredo-teste")
CHAVE = "35250905062033000260550018643570591375693811"


def relogio():
    return datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA)


def montar(tmp_path, receita, handler=None):
    config = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base="12345678")
    transporte = httpx.MockTransport(handler) if handler else receita.transporte()
    cliente = ClienteReceita(config, GerenteToken(CRED, transporte), transporte)
    repo = RepositorioSolicitacoes(Banco(tmp_path / "dados.db"))
    return ServicoConsultas(config, cliente, repo, ArmazemArquivos(tmp_path), relogio)


@pytest.fixture
def svc(tmp_path, receita):
    return montar(tmp_path, receita)


def test_abrir_pcont_envia_o_corpo_e_grava(svc, receita):
    s = svc.abrir_darf(PedidoPcont(pa="08/2026", opcao=Opcao.PARCIAL, valor_parcial=Decimal("1500.75")))
    assert s.api == "pcont" and s.situacao == "PENDENTE" and s.parametros
    assert receita.corpos[-1] == ("pcont", {"urlRetorno": "", "pa": "08/2026",
                                            "opcaoPagamento": "PAGAMENTO_PARCIAL", "valorDarfParcial": 1500.75})
    assert receita.requisicoes[-1].url.path == "/prr-apuracao-cbs/v2/pcont/12345678"


def test_abrir_rad_envia_as_chaves(svc, receita):
    s = svc.abrir_darf(PedidoRad(chaves=(CHAVE,), opcao=Opcao.TOTAL))
    assert s.api == "rad"
    assert receita.corpos[-1][1]["chaveDFE"] == [CHAVE]


def test_darf_nao_gasta_a_cota_das_consultas(svc):
    for mes in range(1, 7):
        svc.abrir_darf(PedidoPcont(pa=f"{mes:02d}/2026", opcao=Opcao.TOTAL))
    assert all(svc.cota(api).usadas == 0 for api in ("debitos", "creditos", "pagamentos", "recolhimentos"))
    assert len(svc.recentes()) == 6


def test_pedido_identico_em_andamento_e_recusado(svc, receita):
    pedido = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL)
    svc.abrir_darf(pedido)
    with pytest.raises(PedidoDuplicado):
        svc.abrir_darf(pedido)
    assert len([c for c in receita.corpos if c[0] == "pcont"]) == 1


def test_pedido_identico_concorrente_gera_um_so(svc, receita):
    from concurrent.futures import ThreadPoolExecutor

    pedido = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL)

    def tentar(_):
        try:
            svc.abrir_darf(pedido)
            return True
        except PedidoDuplicado:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(tentar, range(8))) == 1
    assert len([c for c in receita.corpos if c[0] == "pcont"]) == 1


def test_pedido_igual_e_liberado_depois_de_concluido(svc, receita):
    pedido = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL)
    s = svc.abrir_darf(pedido)
    receita.concluir(s.tiquete, darf_pcont_valido(s.tiquete))
    svc.atualizar(s.id)
    assert svc.abrir_darf(pedido).id != s.id


def test_429_no_darf_nao_marca_cota_esgotada(tmp_path, receita):
    svc = montar(tmp_path, receita, lambda req: httpx.Response(429, json={}) if "/pcont/" in req.url.path else receita._tratar(req))
    with pytest.raises(CotaExcedida):
        svc.abrir_darf(PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL))
    assert svc.recentes() == []
    assert not svc.cota("debitos").esgotada


def test_falha_de_rede_no_darf_fica_incerta_e_bloqueia_repeticao(tmp_path, receita):
    def handler(req):
        if "/pcont/" in req.url.path:
            raise httpx.ConnectError("sem resposta")
        return receita._tratar(req)

    svc = montar(tmp_path, receita, handler)
    pedido = PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL)
    with pytest.raises(ErroApuracao):
        svc.abrir_darf(pedido)
    assert svc.recentes()[0].situacao == "INCERTA"
    with pytest.raises(PedidoDuplicado):
        svc.abrir_darf(pedido)


def test_resultado_darf_pcont(svc, receita):
    s = svc.abrir_darf(PedidoPcont(pa="08/2026", opcao=Opcao.TOTAL))
    assert svc.resultado_darf(s.id) is None  # ainda sem arquivo
    receita.concluir(s.tiquete, darf_pcont_valido(s.tiquete))
    atualizada = svc.atualizar(s.id)
    assert atualizada.avisos is None  # o retorno bate com o schema oficial
    r = svc.resultado_darf(s.id)
    assert r.sucesso and r.total == Decimal("1536.10") and r.vencimento == "2026-08-13"


def test_resultado_darf_rad_e_erro_de_negocio(svc, receita):
    s = svc.abrir_darf(PedidoRad(chaves=(CHAVE,), opcao=Opcao.TOTAL))
    receita.concluir(s.tiquete, darf_rad_valido(s.tiquete))
    svc.atualizar(s.id)
    assert svc.resultado_darf(s.id).principal == Decimal("115.55")

    t = svc.abrir_darf(PedidoRad(chaves=(CHAVE[:-1] + "0",), opcao=Opcao.TOTAL))
    receita.concluir(t.tiquete, {"tiqueteSolicitacao": t.tiquete, "cdRetorno": "DFE_NAO_ENCONTRADO", "mensagem": "Documento fiscal não encontrado."})
    svc.atualizar(t.id)
    erro = svc.resultado_darf(t.id)
    assert not erro.sucesso and erro.codigo == "DFE_NAO_ENCONTRADO"


def test_resultado_darf_de_consulta_comum_e_none(svc):
    s = svc.abrir("debitos")
    assert svc.resultado_darf(s.id) is None
    assert svc.resultado_darf(999) is None

import httpx
import pytest

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.rfb.erros import (
    CredenciaisAusentes,
    CredenciaisRecusadas,
    LimiteToken,
    RespostaInesperada,
)
from apuracao_cbs.rfb.token import GerenteToken
from falso.servidor_receita import ReceitaFalsa

CRED = Credenciais("id-teste", "segredo-teste")


class Relogio:
    def __init__(self):
        self.agora = 1_000_000.0

    def __call__(self):
        return self.agora


def test_segunda_chamada_reusa_token(receita):
    g = GerenteToken(CRED, receita.transporte())
    assert g.obter() == g.obter()
    assert receita.tokens_emitidos == 1


def test_basic_recusado_tenta_corpo():
    receita = ReceitaFalsa(modo_auth="corpo")
    g = GerenteToken(CRED, receita.transporte())
    assert g.obter().startswith("tok-")
    assert receita.tokens_emitidos == 1


def test_credencial_errada_levanta_recusadas(receita):
    g = GerenteToken(Credenciais("id-teste", "errado"), receita.transporte())
    with pytest.raises(CredenciaisRecusadas):
        g.obter()


@pytest.mark.parametrize("modo", ["basic", "corpo"])
def test_secret_com_caracteres_especiais(modo):
    segredo = "a+b&c%d e:f"
    receita = ReceitaFalsa(client_secret=segredo, modo_auth=modo)
    g = GerenteToken(Credenciais("id-teste", segredo), receita.transporte())
    assert g.obter().startswith("tok-")


def test_token_renovado_depois_do_vencimento(receita):
    relogio = Relogio()
    g = GerenteToken(CRED, receita.transporte(), relogio)
    primeiro = g.obter()
    relogio.agora += 3400  # passou de 3600 s menos 5 min de folga
    assert g.obter() != primeiro
    assert receita.tokens_emitidos == 2


def test_terceiro_token_na_hora_levanta_cota(receita):
    relogio = Relogio()
    g = GerenteToken(CRED, receita.transporte(), relogio)
    g.obter(forcar=True)
    g.obter(forcar=True)
    antes = len(receita.requisicoes)
    with pytest.raises(LimiteToken):
        g.obter(forcar=True)
    assert len(receita.requisicoes) == antes  # sem chamar a rede
    relogio.agora += 3601
    assert g.obter(forcar=True).startswith("tok-")


@pytest.mark.parametrize("cred", [Credenciais("", "x"), Credenciais("x", "  ")])
def test_credencial_vazia_levanta_ausentes_sem_rede(receita, cred):
    g = GerenteToken(cred, receita.transporte())
    with pytest.raises(CredenciaisAusentes):
        g.obter()
    assert receita.requisicoes == []


def test_excecao_nao_contem_secret(receita):
    g = GerenteToken(Credenciais("id-teste", "segredo-confidencial"), receita.transporte())
    with pytest.raises(CredenciaisRecusadas) as info:
        g.obter()
    assert "segredo-confidencial" not in str(info.value)
    assert "segredo-confidencial" not in repr(info.value)


def test_resposta_sem_access_token_levanta_inesperada():
    transporte = httpx.MockTransport(lambda req: httpx.Response(200, json={"token_type": "Bearer"}))
    g = GerenteToken(CRED, transporte)
    with pytest.raises(RespostaInesperada):
        g.obter()


def test_tentativas_com_falha_tambem_contam_para_o_limite(receita):
    g = GerenteToken(Credenciais("id-teste", "errado"), receita.transporte(), Relogio())
    for _ in range(2):
        with pytest.raises(CredenciaisRecusadas):
            g.obter()
    antes = len(receita.requisicoes)
    with pytest.raises(LimiteToken):
        g.obter()
    assert len(receita.requisicoes) == antes


def test_falha_de_rede_vira_erro_amigavel_sem_secret():
    from apuracao_cbs.rfb.erros import ErroApuracao

    def quebrar(req):
        raise httpx.ConnectError(f"falha: {req.headers.get('authorization')} {req.content}")

    g = GerenteToken(Credenciais("id", "segredo-confidencial"), httpx.MockTransport(quebrar))
    with pytest.raises(ErroApuracao) as info:
        g.obter()
    assert "segredo-confidencial" not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_expires_in_curto_nao_consome_emissao_a_cada_chamada():
    receita = ReceitaFalsa(expires_in=100)
    g = GerenteToken(CRED, receita.transporte(), Relogio())
    g.obter()
    g.obter()
    assert receita.tokens_emitidos == 1


@pytest.mark.parametrize("corpo", [{"error": "unauthorized_client"}, {}])
def test_qualquer_401_vira_credenciais_recusadas(corpo):
    g = GerenteToken(CRED, httpx.MockTransport(lambda req: httpx.Response(401, json=corpo)))
    with pytest.raises(CredenciaisRecusadas):
        g.obter()


def test_modo_descoberto_fica_disponivel():
    receita = ReceitaFalsa(modo_auth="corpo")
    g = GerenteToken(CRED, receita.transporte())
    assert g.modo is None
    g.obter()
    assert g.modo == "corpo"


def test_429_do_servidor_de_token_vira_limite_token():
    g = GerenteToken(CRED, httpx.MockTransport(lambda req: httpx.Response(429, json={})))
    with pytest.raises(LimiteToken):
        g.obter()


def test_limite_de_token_nao_e_cota_de_consulta():
    from apuracao_cbs.rfb.erros import CotaExcedida

    assert not issubclass(LimiteToken, CotaExcedida)


def test_obter_em_threads_emite_um_token_so():
    from concurrent.futures import ThreadPoolExecutor

    receita = ReceitaFalsa()
    g = GerenteToken(CRED, receita.transporte())
    with ThreadPoolExecutor(8) as pool:
        tokens = list(pool.map(lambda _: g.obter(), range(8)))
    assert len(set(tokens)) == 1 and receita.tokens_emitidos == 1

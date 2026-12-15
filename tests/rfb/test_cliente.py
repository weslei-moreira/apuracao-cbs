import pytest

from apuracao_cbs.config.cofre import Credenciais
from apuracao_cbs.config.configuracao import Ambiente, Configuracao
from apuracao_cbs.rfb.cliente import ClienteReceita, Situacao
from apuracao_cbs.rfb.erros import ArquivoIndisponivel, CotaExcedida, CredenciaisRecusadas
from apuracao_cbs.rfb.token import GerenteToken

CRED = Credenciais("id-teste", "segredo-teste")


def montar(receita, ambiente=Ambiente.PRODUCAO_RESTRITA, cred=CRED):
    config = Configuracao(ambiente=ambiente, cnpj_base="12345678")
    transporte = receita.transporte()
    return ClienteReceita(config, GerenteToken(cred, transporte), transporte)


def test_abrir_consulta_devolve_tiquete(receita):
    assert montar(receita).abrir_consulta("debitos").startswith("TQ-")


def test_cnpj_base_vai_no_caminho(receita):
    montar(receita).abrir_consulta("creditos")
    ultima = receita.requisicoes[-1]
    assert ultima.method == "POST"
    assert ultima.url.path == "/prr-apuracao-cbs/v2/creditos/12345678"
    assert ultima.content == b'{"urlRetorno":""}' or ultima.content == b'{"urlRetorno": ""}'


def test_producao_usa_prefixo_sem_prr(receita):
    montar(receita, Ambiente.PRODUCAO).abrir_consulta("debitos")
    assert receita.requisicoes[-1].url.path == "/apuracao-cbs/v2/debitos/12345678"


def test_quinta_consulta_levanta_cota_excedida_sem_repetir(receita):
    cliente = montar(receita)
    for _ in range(4):
        cliente.abrir_consulta("debitos")
    with pytest.raises(CotaExcedida):
        cliente.abrir_consulta("debitos")
    assert receita.consultas_por_api["debitos"] == 5


def test_situacao_concluida(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    assert cliente.situacao(tiquete).situacao is Situacao.PENDENTE
    receita.concluir(tiquete, {})
    resultado = cliente.situacao(tiquete)
    assert resultado.situacao is Situacao.CONCLUIDA
    assert resultado.codigo_erro is None


def test_situacao_erro_traz_codigo(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    receita.situacoes[tiquete] = "ERRO"
    resultado = cliente.situacao(tiquete)
    assert resultado.situacao is Situacao.ERRO
    assert resultado.codigo_erro == "ERRO"
    assert resultado.mensagem_erro


def test_link_download_404_levanta_arquivo_indisponivel(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    with pytest.raises(ArquivoIndisponivel):
        cliente.link_download(tiquete)


def test_baixar_arquivo_sem_authorization(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    receita.concluir(tiquete, {"apuracao": []})
    arquivo = cliente.baixar_arquivo(cliente.link_download(tiquete))
    assert arquivo == {"apuracao": []}
    assert "authorization" not in receita.requisicoes[-1].headers


def test_repr_do_link_nao_mostra_url(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    receita.concluir(tiquete, {})
    link = cliente.link_download(tiquete)
    assert "storage.falso" not in repr(link)
    assert "segredo-temporario" not in repr(link)
    assert link.expira_em == "2026-12-17T14:30:00Z"


def test_mensagem_de_erro_nao_contem_url_assinada(receita):
    cliente = montar(receita)
    tiquete = cliente.abrir_consulta("debitos")
    receita.concluir(tiquete, {})
    link = cliente.link_download(tiquete)
    del receita.arquivos[tiquete]
    with pytest.raises(ArquivoIndisponivel) as info:
        cliente.baixar_arquivo(link)
    assert "storage.falso" not in str(info.value)
    assert "segredo-temporario" not in str(info.value)


def test_testar_conexao_so_pede_token(receita):
    assert montar(receita).testar_conexao() == "basic"
    assert [r.url.path for r in receita.requisicoes] == ["/token"]


def test_token_invalido_levanta_recusadas(receita):
    cliente = montar(receita, cred=Credenciais("id-teste", "errado"))
    with pytest.raises(CredenciaisRecusadas):
        cliente.abrir_consulta("debitos")


def test_falha_de_rede_no_download_nao_vaza_url():
    import httpx

    from apuracao_cbs.rfb.cliente import LinkDownload
    from apuracao_cbs.rfb.erros import ErroApuracao

    def quebrar(req):
        raise httpx.ConnectError(f"falha ao conectar em {req.url}")

    config = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base="12345678")
    transporte = httpx.MockTransport(quebrar)
    cliente = ClienteReceita(config, GerenteToken(CRED, transporte), transporte)
    link = LinkDownload("https://storage.falso/arquivo/TQ-1?X-Amz-Signature=segredo-temporario")
    with pytest.raises(ErroApuracao) as info:
        cliente.baixar_arquivo(link)
    assert "segredo-temporario" not in str(info.value)
    assert "storage.falso" not in str(info.value)
    assert info.value.__cause__ is None

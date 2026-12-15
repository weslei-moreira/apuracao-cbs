import pytest
from fastapi.testclient import TestClient

from apuracao_cbs.config.cofre import CofreMemoria, Credenciais
from apuracao_cbs.config.configuracao import carregar_configuracao
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web.app import criar_app

SEGREDO = "segredo-teste"


@pytest.fixture
def ambiente(tmp_path, receita):
    cofre = CofreMemoria()

    def fabrica(config, credenciais):
        transporte = receita.transporte()
        return ClienteReceita(config, GerenteToken(credenciais, transporte), transporte)

    app = criar_app(tmp_path, cofre, fabrica)
    cliente = TestClient(app, base_url="http://127.0.0.1:8765")
    cliente.headers["X-CSRF-Token"] = app.state.csrf_token
    return cliente, cofre, tmp_path


def salvar(cliente, segredo=SEGREDO, cnpj="12345678", cid="id-teste"):
    return cliente.post(
        "/configuracao",
        data={
            "ambiente": "prr-apuracao-cbs",
            "cnpj_base": cnpj,
            "client_id": cid,
            "client_secret": segredo,
            "csrf_token": cliente.headers["X-CSRF-Token"],
        },
    )


def test_pagina_inicial_nao_exibe_secret_salvo(ambiente):
    cliente, cofre, _ = ambiente
    cofre.gravar(Credenciais("id-teste", "segredo-guardado"))
    r = cliente.get("/")
    assert r.status_code == 200
    assert "segredo-guardado" not in r.text
    assert "credencial salva" in r.text.lower()


def test_salvar_grava_no_cofre_e_nao_em_arquivo(ambiente):
    cliente, cofre, pasta = ambiente
    r = salvar(cliente)
    assert r.status_code == 200
    assert cofre.ler() == Credenciais("id-teste", SEGREDO)
    assert carregar_configuracao(pasta).cnpj_base == "12345678"
    for arquivo in pasta.rglob("*"):
        if arquivo.is_file():
            assert SEGREDO not in arquivo.read_text(encoding="utf-8", errors="ignore")


def test_cnpj_invalido_retorna_422(ambiente):
    cliente, cofre, pasta = ambiente
    r = salvar(cliente, cnpj="12345678000199")
    assert r.status_code == 422
    assert "8 dígitos" in r.text
    assert cofre.ler() is None
    assert carregar_configuracao(pasta) is None


def test_secret_vazio_mantem_o_guardado(ambiente):
    cliente, cofre, _ = ambiente
    salvar(cliente)
    r = salvar(cliente, segredo="")
    assert r.status_code == 200
    assert cofre.ler().client_secret == SEGREDO


def test_secret_vazio_sem_credencial_previa_retorna_422(ambiente):
    cliente, cofre, _ = ambiente
    assert salvar(cliente, segredo="").status_code == 422
    assert cofre.ler() is None


def test_testar_conexao_ok(ambiente):
    cliente, _, _ = ambiente
    salvar(cliente)
    r = cliente.post("/testar-conexao")
    assert r.json() == {"ok": True, "modo": "basic"}


def test_testar_conexao_sem_configuracao(ambiente):
    cliente, _, _ = ambiente
    r = cliente.post("/testar-conexao")
    assert r.json()["ok"] is False
    assert "configure" in r.json()["mensagem"].lower()


def test_testar_conexao_credencial_errada_mensagem_amigavel(ambiente):
    cliente, _, _ = ambiente
    salvar(cliente, segredo="outro-segredo-errado")
    r = cliente.post("/testar-conexao")
    assert r.json()["ok"] is False
    assert "recusou" in r.json()["mensagem"].lower()


def test_nenhuma_resposta_contem_o_secret(ambiente):
    cliente, _, _ = ambiente
    segredo = "segredo-muito-especifico-123"
    respostas = [
        salvar(cliente, segredo=segredo),
        cliente.get("/"),
        cliente.post("/testar-conexao"),
        salvar(cliente, segredo=segredo, cnpj="1"),
    ]
    for r in respostas:
        assert segredo not in r.text


def test_app_so_aceita_host_local(ambiente):
    cliente, _, _ = ambiente
    r = cliente.get("/", headers={"Host": "exemplo.com"})
    assert r.status_code == 400


def test_post_sem_token_csrf_retorna_403(ambiente):
    cliente, cofre, _ = ambiente
    sem_token = TestClient(cliente.app, base_url="http://127.0.0.1:8765")
    dados = {"ambiente": "prr-apuracao-cbs", "cnpj_base": "12345678", "client_id": "x", "client_secret": "y"}
    assert sem_token.post("/configuracao", data=dados).status_code == 403
    assert sem_token.post("/testar-conexao").status_code == 403
    assert cofre.ler() is None


def test_post_com_token_errado_retorna_403(ambiente):
    cliente, _, _ = ambiente
    r = cliente.post("/testar-conexao", headers={"X-CSRF-Token": "errado"})
    assert r.status_code == 403


@pytest.mark.parametrize(
    "cabecalhos",
    [{"Origin": "https://site-malicioso.example"}, {"Sec-Fetch-Site": "cross-site"}],
)
def test_post_de_outra_origem_retorna_403(ambiente, cabecalhos):
    cliente, _, _ = ambiente
    assert cliente.post("/testar-conexao", headers=cabecalhos).status_code == 403


def test_pagina_inicial_embute_o_token_csrf(ambiente):
    cliente, _, _ = ambiente
    token = cliente.headers["X-CSRF-Token"]
    assert f'name="csrf_token" value="{token}"' in cliente.get("/").text


def test_varios_cliques_reusam_o_token(ambiente, receita):
    cliente, _, _ = ambiente
    salvar(cliente)
    respostas = [cliente.post("/testar-conexao").json() for _ in range(3)]
    assert respostas == [{"ok": True, "modo": "basic"}] * 3
    assert receita.tokens_emitidos == 1


def test_credencial_errada_repetida_nao_martela_a_receita(ambiente, receita):
    cliente, _, _ = ambiente
    salvar(cliente, segredo="errado-errado")
    for _ in range(5):
        cliente.post("/testar-conexao")
    posts_no_token = [r for r in receita.requisicoes if r.url.path == "/token"]
    assert len(posts_no_token) <= 4  # 2 chamadas x (Basic + corpo); depois só o limite local


def test_testar_conexao_sem_internet_responde_amigavel(tmp_path):
    import httpx

    def quebrar(req):
        raise httpx.ConnectError("sem rede")

    def fabrica(config, credenciais):
        t = httpx.MockTransport(quebrar)
        return ClienteReceita(config, GerenteToken(credenciais, t), t)

    app = criar_app(tmp_path, CofreMemoria(), fabrica)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers["X-CSRF-Token"] = app.state.csrf_token
    salvar(c)
    r = c.post("/testar-conexao")
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "internet" in r.json()["mensagem"].lower()


def test_salvar_redireciona_para_o_f5_nao_reenviar(ambiente):
    cliente, _, _ = ambiente
    r = cliente.post(
        "/configuracao",
        data={"ambiente": "prr-apuracao-cbs", "cnpj_base": "12345678", "client_id": "id-teste",
              "client_secret": SEGREDO, "csrf_token": cliente.headers["X-CSRF-Token"]},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/?ok=salva"
    assert "Configuração salva." in cliente.get("/?ok=salva").text
    assert "Configuração salva." not in cliente.get("/").text
    assert "Configuração salva." not in cliente.get("/?ok=<script>").text

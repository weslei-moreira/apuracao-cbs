import os
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import apuracao_cbs
from apuracao_cbs import __main__ as principal


@pytest.fixture
def espiao(monkeypatch):
    chamadas = {"uvicorn": None, "navegador": [], "app": None}
    monkeypatch.setattr(principal.uvicorn, "Config", lambda app, **kw: (app, kw))
    monkeypatch.setattr(principal.uvicorn, "Server", lambda config: SimpleNamespace(run=lambda: chamadas.update(uvicorn=config)))
    monkeypatch.setattr(principal, "_agendar_navegador", lambda url: chamadas["navegador"].append(url))

    def falso_criar_app(pasta, cofre, fabrica, **kw):
        chamadas["app"] = pasta
        return object()

    monkeypatch.setattr(principal, "criar_app", falso_criar_app)
    return chamadas


def test_versao_imprime_e_nao_sobe_servidor(capsys, espiao):
    assert principal.main(["--versao"]) == 0
    assert apuracao_cbs.__version__ in capsys.readouterr().out
    assert espiao["uvicorn"] is None


def test_padrao_abre_o_navegador_so_no_computador_local(espiao, tmp_path):
    assert principal.main(["--pasta-dados", str(tmp_path / "dados")]) == 0
    _, kw = espiao["uvicorn"]
    assert kw["host"] == "127.0.0.1" and 1024 <= kw["port"] <= 65535
    assert len(espiao["navegador"]) == 1 and espiao["navegador"][0].startswith(f"http://127.0.0.1:{kw['port']}/?chave=")


def test_sem_navegador_e_porta_escolhida(espiao, tmp_path):
    porta = _porta_livre()
    assert principal.main(["--sem-navegador", "--porta", str(porta), "--pasta-dados", str(tmp_path)]) == 0
    assert espiao["navegador"] == [] and espiao["uvicorn"][1]["port"] == porta


def test_pasta_de_dados_e_criada_e_usada(espiao, tmp_path):
    destino = tmp_path / "nova" / "pasta"
    principal.main(["--sem-navegador", "--pasta-dados", str(destino)])
    assert destino.is_dir() and espiao["app"] == destino


def test_pasta_padrao_vem_do_localappdata(espiao, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    principal.main(["--sem-navegador"])
    assert espiao["app"] == tmp_path / "apuracao-cbs"


@pytest.mark.parametrize("porta", ["80", "70000", "abc", "-1"])
def test_porta_invalida_e_recusada(porta, espiao):
    with pytest.raises(SystemExit) as erro:
        principal.main(["--porta", porta])
    assert erro.value.code == 2 and espiao["uvicorn"] is None


def test_porta_ocupada_da_mensagem_clara(espiao, tmp_path, capsys):
    with socket.socket() as ocupada:
        ocupada.bind(("127.0.0.1", 0))
        ocupada.listen()
        porta = ocupada.getsockname()[1]
        assert principal.main(["--sem-navegador", "--porta", str(porta), "--pasta-dados", str(tmp_path)]) == 1
    assert "já está em uso" in capsys.readouterr().out and espiao["uvicorn"] is None


def test_mensagem_de_inicio_diz_como_encerrar(espiao, tmp_path, capsys):
    principal.main(["--sem-navegador", "--pasta-dados", str(tmp_path)])
    saida = capsys.readouterr().out
    assert "http://127.0.0.1:" in saida and "feche esta janela" in saida.lower()


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_diagnostico_confere_modelos_schemas_cofre_e_pasta(capsys, tmp_path):
    assert principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)]) == 0
    saida = capsys.readouterr().out
    for item in ("Telas", "Schemas da Receita", "Cofre de credenciais", "Pasta de dados", "SQLite"):
        assert item in saida
    assert "estilo comum" in saida  # sem o _estilo.css, todas as telas quebram
    assert "FALHOU" not in saida


def test_diagnostico_aponta_a_falha_e_devolve_1(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(principal, "carregar_schema", lambda api: (_ for _ in ()).throw(FileNotFoundError("sem schema")))
    assert principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)]) == 1
    assert "FALHOU" in capsys.readouterr().out


# ---------------- chave de acesso por execução ----------------
def test_main_abre_o_navegador_com_a_chave_de_acesso(espiao, tmp_path):
    principal.main(["--pasta-dados", str(tmp_path)])
    url = espiao["navegador"][0]
    assert "?chave=" in url and len(url.split("?chave=")[1]) >= 20


def test_a_chave_muda_a_cada_execucao(espiao, tmp_path):
    principal.main(["--pasta-dados", str(tmp_path)])
    principal.main(["--pasta-dados", str(tmp_path)])
    assert espiao["navegador"][0] != espiao["navegador"][1]


def test_servidor_real_exige_a_chave_e_troca_por_cookie(tmp_path):
    import threading
    import time

    import httpx
    import uvicorn

    from apuracao_cbs.config.cofre import CofreMemoria
    from apuracao_cbs.web.app import criar_app

    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None, chave_acesso="chave-secreta-de-teste-123")
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    for _ in range(50):
        if servidor.started:
            break
        time.sleep(0.1)
    try:
        base = f"http://127.0.0.1:{porta}"
        with httpx.Client(follow_redirects=False) as c:
            assert c.get(f"{base}/").status_code == 403                                    # outro usuário do mesmo PC
            assert c.get(f"{base}/?chave=errada").status_code == 403
            assert c.post(f"{base}/testar-conexao", headers={"X-CSRF-Token": "x"}).status_code == 403
            r = c.get(f"{base}/consultas?chave=chave-secreta-de-teste-123")
            assert r.status_code == 303 and r.headers["location"] == "/consultas"           # a chave sai da URL
            cookie = r.headers["set-cookie"].lower()
            assert "httponly" in cookie and "samesite=strict" in cookie
            assert c.get(f"{base}/consultas").status_code == 200                           # o cookie vale
    finally:
        servidor.should_exit = True
        fio.join(timeout=5)


def test_sem_chave_configurada_o_app_continua_aberto_para_os_testes(tmp_path):
    from fastapi.testclient import TestClient

    from apuracao_cbs.config.cofre import CofreMemoria
    from apuracao_cbs.web.app import criar_app

    c = TestClient(criar_app(tmp_path, CofreMemoria(), lambda a, b: None), base_url="http://127.0.0.1:8765")
    assert c.get("/").status_code == 200


# ---------------- diagnóstico e pasta de dados ----------------
def test_diagnostico_exige_o_cofre_do_windows(capsys, tmp_path, monkeypatch):
    import keyring
    from keyring.backends import fail

    monkeypatch.setattr(keyring, "get_keyring", lambda: fail.Keyring())
    assert principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)]) == 1
    assert "FALHOU" in capsys.readouterr().out


def test_diagnostico_monta_o_app_e_importa_as_dependencias(capsys, tmp_path):
    assert principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)]) == 0
    saida = capsys.readouterr().out
    for item in ("Dependências", "Aplicativo", "Certificados"):
        assert item in saida


def test_diagnostico_nao_cria_a_pasta_nem_apaga_arquivo_existente(capsys, tmp_path):
    inexistente = tmp_path / "nao" / "existe"
    principal.main(["--diagnostico", "--pasta-dados", str(inexistente)])
    assert not inexistente.exists()
    (tmp_path / ".diagnostico").write_text("meu arquivo", encoding="utf-8")
    principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)])
    assert (tmp_path / ".diagnostico").read_text(encoding="utf-8") == "meu arquivo"


def test_pasta_de_dados_que_e_arquivo_e_recusada(espiao, tmp_path):
    arquivo = tmp_path / "arquivo.txt"
    arquivo.write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit) as erro:
        principal.main(["--pasta-dados", str(arquivo)])
    assert erro.value.code == 2 and espiao["uvicorn"] is None


def test_pasta_relativa_vira_caminho_absoluto(espiao, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    principal.main(["--sem-navegador", "--pasta-dados", "dados_locais"])
    assert espiao["app"] == (tmp_path / "dados_locais").resolve() and espiao["app"].is_absolute()


# ---------------- abrir de novo encerra o anterior ----------------
def _abrir(pasta):
    return subprocess.Popen(
        [sys.executable, "-m", "apuracao_cbs", "--sem-navegador", "--pasta-dados", str(pasta)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def _ate_subir(processo):
    lidas = []
    for linha in processo.stdout:
        lidas.append(linha)
        if "Para encerrar" in linha:
            return "".join(lidas)
    raise AssertionError("não subiu: " + "".join(lidas))


def test_abrir_de_novo_encerra_o_anterior_e_so_na_mesma_pasta(tmp_path):
    (tmp_path / "a").mkdir()
    abertos = [_abrir(tmp_path / "a"), _abrir(tmp_path / "b")]
    try:
        for p in abertos:
            _ate_subir(p)
        abertos.append(_abrir(tmp_path / "a"))
        assert "já estava aberto" in _ate_subir(abertos[2])
        assert abertos[0].wait(timeout=5) == 0                      # saiu sozinho, sem ser morto
        assert abertos[1].poll() is None and abertos[2].poll() is None
        abertos[2].kill()                                           # fechado no X: não pode travar o próximo
        abertos[2].wait(timeout=5)
        abertos.append(_abrir(tmp_path / "a"))
        assert "já estava aberto" not in _ate_subir(abertos[3])
    finally:
        for p in abertos:
            p.kill()
            p.wait(timeout=5)
            p.stdout.close()


def test_o_anterior_termina_o_pedido_em_andamento_antes_de_sair(tmp_path, monkeypatch):
    """Um pedido de DARF cortado no meio deixaria dúvida se a Receita o recebeu."""
    import httpx
    from fastapi import FastAPI

    app, entrou, saida = FastAPI(), threading.Event(), {}

    @app.get("/lento")
    def lento():
        entrou.set()
        time.sleep(1.5)
        saida["terminou"] = time.monotonic()
        return "ok"

    monkeypatch.setattr(principal, "criar_app", lambda *a, **kw: app)
    porta = _porta_livre()
    antigo = threading.Thread(target=principal.main, daemon=True,
                              args=(["--sem-navegador", "--porta", str(porta), "--pasta-dados", str(tmp_path)],))
    antigo.start()

    def pedir():
        for _ in range(50):
            try:
                saida["resposta"] = httpx.get(f"http://127.0.0.1:{porta}/lento", timeout=10).status_code
                return
            except httpx.ConnectError:
                time.sleep(0.1)

    cliente = threading.Thread(target=pedir, daemon=True)
    cliente.start()
    assert entrou.wait(10)
    nova = principal.Instancia(tmp_path)
    try:
        assert nova.assumir(lambda: None, espera=10)
        assumiu = time.monotonic()
        cliente.join(5)
        antigo.join(5)
        assert saida["resposta"] == 200 and saida["terminou"] <= assumiu and not antigo.is_alive()
    finally:
        nova.soltar()


def test_se_o_anterior_nao_sai_avisa_e_nao_sobe(espiao, tmp_path, capsys, monkeypatch):
    presa = principal.Instancia(tmp_path)
    assert presa.assumir(lambda: None)
    original = principal.Instancia.assumir
    monkeypatch.setattr(principal.Instancia, "assumir", lambda self, aviso: original(self, aviso, espera=0.3))
    try:
        assert principal.main(["--sem-navegador", "--pasta-dados", str(tmp_path)]) == 1
    finally:
        presa.soltar()
    assert "Feche a outra janela" in capsys.readouterr().out and espiao["uvicorn"] is None
    assert not (tmp_path / "encerrar.pedido").exists()

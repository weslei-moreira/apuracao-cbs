import socket

import pytest

import apuracao_cbs
from apuracao_cbs import __main__ as principal


@pytest.fixture
def espiao(monkeypatch):
    chamadas = {"uvicorn": None, "navegador": [], "app": None}
    monkeypatch.setattr(principal.uvicorn, "run", lambda app, **kw: chamadas.update(uvicorn=(app, kw)))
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
    assert espiao["navegador"] == [f"http://127.0.0.1:{kw['port']}/"]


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
    assert "FALHOU" not in saida


def test_diagnostico_aponta_a_falha_e_devolve_1(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(principal, "carregar_schema", lambda api: (_ for _ in ()).throw(FileNotFoundError("sem schema")))
    assert principal.main(["--diagnostico", "--pasta-dados", str(tmp_path)]) == 1
    assert "FALHOU" in capsys.readouterr().out

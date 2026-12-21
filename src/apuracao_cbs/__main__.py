"""Ponto de entrada: sobe o servidor local (só em 127.0.0.1) e abre o navegador."""

from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import secrets
import socket
import ssl
import sys
import tempfile
import sqlite3
import threading
import webbrowser
from pathlib import Path

import uvicorn

from apuracao_cbs import __version__
from apuracao_cbs.config.cofre import CofreWindows, Credenciais
from apuracao_cbs.config.configuracao import Configuracao
from apuracao_cbs.databricks.conexao import SERVICO_COFRE
from apuracao_cbs.instancia import Instancia
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.schemas import carregar_schema
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web.app import criar_app

HOST = "127.0.0.1"


def pasta_de_dados() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "apuracao-cbs"


def fabrica(config: Configuracao, credenciais: Credenciais) -> ClienteReceita:
    return ClienteReceita(config, GerenteToken(credenciais))


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _porta(texto: str) -> int:
    try:
        valor = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError("informe um número") from None
    if not 1024 <= valor <= 65535:
        raise argparse.ArgumentTypeError("use uma porta entre 1024 e 65535")
    return valor


def _agendar_navegador(url: str) -> None:
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()


def _porta_em_uso(porta: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind((HOST, porta))
        except OSError:
            return True
    return False


TELAS_OBRIGATORIAS = {"configuracao", "consultas", "darf", "darf_detalhe", "importar",
                      "estabelecimentos", "conciliacao", "simulador", "databricks", "explorador"}
DEPENDENCIAS = ("fastapi", "uvicorn", "httpx", "certifi", "jinja2", "jsonschema", "openpyxl", "defusedxml",
                "pydantic", "keyring", "python_multipart")


def _pasta(texto: str) -> Path:
    caminho = Path(texto).expanduser().resolve()
    if caminho.exists() and not caminho.is_dir():
        raise argparse.ArgumentTypeError("esse caminho é um arquivo, não uma pasta")
    return caminho


def diagnostico(pasta: Path) -> int:
    """Confere o que o pacote precisa para funcionar (útil para suporte). Não grava credenciais."""
    def verificar(nome: str, teste) -> bool:
        try:
            detalhe = teste()
        except Exception as erro:  # noqa: BLE001 - o objetivo é relatar qualquer falha
            print(f"  FALHOU  {nome}: {type(erro).__name__}: {erro}")
            return False
        print(f"  ok      {nome}: {detalhe}")
        return True

    def telas() -> str:
        modelos = Path(__file__).parent / "web" / "templates"
        presentes = {p.stem for p in modelos.glob("*.html")}
        faltam = sorted(TELAS_OBRIGATORIAS - presentes)
        if faltam:
            raise FileNotFoundError("faltam as telas: " + ", ".join(faltam))
        if not (modelos / "_estilo.css").is_file():  # sem ele, toda tela dá erro (TemplateNotFound)
            raise FileNotFoundError("falta o estilo comum das telas (_estilo.css)")
        return f"{len(presentes)} telas e o estilo comum"

    def schemas() -> str:
        for api in ("debitos", "creditos", "pagamentos", "recolhimentos", "pcont", "rad"):
            carregar_schema(api)
        return "6 schemas oficiais"

    def dependencias() -> str:
        for modulo in DEPENDENCIAS:
            importlib.import_module(modulo)
        return f"{len(DEPENDENCIAS)} módulos"

    def certificados() -> str:
        import certifi

        ssl.create_default_context(cafile=certifi.where())
        return "certificados da Receita acessíveis (certifi)"

    def cofre() -> str:
        import keyring

        nome = type(keyring.get_keyring()).__name__
        if sys.platform == "win32" and "WinVault" not in nome:
            raise RuntimeError(f"o Cofre de Credenciais do Windows não está ativo (backend: {nome})")
        return nome

    def aplicativo() -> str:
        from fastapi.testclient import TestClient

        from apuracao_cbs.config.cofre import CofreMemoria

        with tempfile.TemporaryDirectory() as temporaria:
            cliente = TestClient(criar_app(Path(temporaria), CofreMemoria(), lambda c, k: None),
                                 base_url=f"http://{HOST}:8765")
            for rota in ("/", "/simulador", "/importar/databricks", "/importar/exemplo/contabilidade.xlsx"):
                resposta = cliente.get(rota)
                if resposta.status_code != 200:
                    raise RuntimeError(f"{rota} respondeu {resposta.status_code}")
        return "telas e planilha de exemplo respondem"

    def gravavel() -> str:
        if not pasta.exists():
            return f"{pasta} (ainda não existe; será criada ao iniciar)"
        with tempfile.NamedTemporaryFile(dir=pasta):
            pass
        return str(pasta)

    print(f"Apuração CBS {__version__} — diagnóstico")
    resultados = [
        verificar("Telas", telas),
        verificar("Schemas da Receita", schemas),
        verificar("Dependências", dependencias),
        verificar("Certificados", certificados),
        verificar("Cofre de credenciais", cofre),
        verificar("Aplicativo", aplicativo),
        verificar("Pasta de dados", gravavel),
        verificar("SQLite", lambda: sqlite3.sqlite_version),
    ]
    return 0 if all(resultados) else 1


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="apuracao-cbs", description="Apuração assistida da CBS (programa local).")
    analisador.add_argument("--versao", action="store_true", help="mostra a versão e sai")
    analisador.add_argument("--diagnostico", action="store_true", help="confere o pacote e sai")
    analisador.add_argument("--sem-navegador", action="store_true", help="não abre o navegador sozinho")
    analisador.add_argument("--porta", type=_porta, help="porta local (padrão: uma livre)")
    analisador.add_argument("--pasta-dados", type=_pasta, help="pasta dos dados (padrão: %%LOCALAPPDATA%%\\apuracao-cbs)")
    args = analisador.parse_args(argv)
    if args.versao:
        print(f"apuracao-cbs {__version__}")
        return 0
    pasta = args.pasta_dados or pasta_de_dados()
    if args.diagnostico:
        return diagnostico(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    instancia = Instancia(pasta)
    try:
        if not instancia.assumir(lambda: print("O programa já estava aberto. Encerrando o anterior (ele termina antes "
                                               "o que estiver fazendo)...", flush=True)):
            print("O programa anterior não encerrou. Feche a outra janela preta e abra de novo.")
            return 1
        return _servir(args, pasta, instancia)
    finally:
        instancia.soltar()


def _servir(args: argparse.Namespace, pasta: Path, instancia: Instancia) -> int:
    porta = args.porta or porta_livre()
    if args.porta and _porta_em_uso(porta):
        print(f"A porta {porta} já está em uso. Feche o outro programa ou escolha outra com --porta.")
        return 1
    chave = secrets.token_urlsafe(24)  # só quem recebe esta chave (o navegador aberto aqui) usa a tela
    url = f"http://{HOST}:{porta}/?chave={chave}"
    app = criar_app(pasta, CofreWindows(), fabrica, chave_acesso=chave, cofre_databricks=CofreWindows(SERVICO_COFRE))
    print(f"Apuração CBS {__version__} rodando. Se o navegador não abrir, use este endereço:", flush=True)
    print(f"  {url}", flush=True)
    print(f"Dados em: {pasta}", flush=True)
    print("Não compartilhe este endereço. Para encerrar, feche esta janela.", flush=True)
    if not args.sem_navegador:
        _agendar_navegador(url)
    servidor = uvicorn.Server(uvicorn.Config(app, host=HOST, port=porta, log_level="warning"))
    # should_exit: para de aceitar pedidos novos e espera os que estão em andamento
    instancia.vigiar(lambda: setattr(servidor, "should_exit", True))
    with contextlib.suppress(KeyboardInterrupt):
        servidor.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

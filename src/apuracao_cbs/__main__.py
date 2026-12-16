"""Ponto de entrada: sobe o servidor local (só em 127.0.0.1) e abre o navegador."""

from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import threading
import webbrowser
from pathlib import Path

import uvicorn

from apuracao_cbs import __version__
from apuracao_cbs.config.cofre import CofreWindows, Credenciais
from apuracao_cbs.config.configuracao import Configuracao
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
        arquivos = sorted(p.name for p in modelos.glob("*.html"))
        if len(arquivos) < 8:
            raise FileNotFoundError(f"só {len(arquivos)} telas encontradas em {modelos}")
        return f"{len(arquivos)} telas"

    def schemas() -> str:
        for api in ("debitos", "creditos", "pagamentos", "recolhimentos", "pcont", "rad"):
            carregar_schema(api)
        return "6 schemas oficiais"

    def cofre() -> str:
        import keyring

        return type(keyring.get_keyring()).__name__

    def gravavel() -> str:
        pasta.mkdir(parents=True, exist_ok=True)
        teste = pasta / ".diagnostico"
        teste.write_text("ok", encoding="utf-8")
        teste.unlink()
        return str(pasta)

    print(f"Apuração CBS {__version__} — diagnóstico")
    resultados = [
        verificar("Telas", telas),
        verificar("Schemas da Receita", schemas),
        verificar("Cofre de credenciais", cofre),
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
    analisador.add_argument("--pasta-dados", type=Path, help="pasta dos dados (padrão: %%LOCALAPPDATA%%\\apuracao-cbs)")
    args = analisador.parse_args(argv)
    if args.versao:
        print(f"apuracao-cbs {__version__}")
        return 0
    pasta = args.pasta_dados or pasta_de_dados()
    if args.diagnostico:
        return diagnostico(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    porta = args.porta or porta_livre()
    if args.porta and _porta_em_uso(porta):
        print(f"A porta {porta} já está em uso. Feche o outro programa ou escolha outra com --porta.")
        return 1
    url = f"http://{HOST}:{porta}/"
    app = criar_app(pasta, CofreWindows(), fabrica)
    print(f"Apuração CBS {__version__} rodando em {url}")
    print(f"Dados em: {pasta}")
    print("Para encerrar, feche esta janela.")
    if not args.sem_navegador:
        _agendar_navegador(url)
    uvicorn.run(app, host=HOST, port=porta, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Ponto de entrada: sobe o servidor local e abre o navegador."""

from __future__ import annotations

import os
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn

from apuracao_cbs.config.cofre import CofreWindows, Credenciais
from apuracao_cbs.config.configuracao import Configuracao
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web.app import criar_app


def pasta_de_dados() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    pasta = Path(base) / "apuracao-cbs"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def fabrica(config: Configuracao, credenciais: Credenciais) -> ClienteReceita:
    return ClienteReceita(config, GerenteToken(credenciais))


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    app = criar_app(pasta_de_dados(), CofreWindows(), fabrica)
    porta = porta_livre()
    threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{porta}/")).start()
    uvicorn.run(app, host="127.0.0.1", port=porta, log_level="warning")


if __name__ == "__main__":
    main()

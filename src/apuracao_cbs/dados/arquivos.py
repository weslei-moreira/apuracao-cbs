"""Armazém dos JSONs brutos baixados da Receita."""

from __future__ import annotations

import json
import re
from pathlib import Path

_NOME_SEGURO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _nome(valor: str) -> str:
    if not _NOME_SEGURO.fullmatch(valor) or ".." in valor:
        raise ValueError("Nome de arquivo inválido.")
    return valor


class ArmazemArquivos:
    def __init__(self, pasta: Path) -> None:
        self._pasta = Path(pasta)

    def gravar(self, api: str, tiquete: str, conteudo: dict) -> str:
        relativo = f"arquivos/{_nome(api)}/{_nome(tiquete)}.json"
        destino = self._pasta / relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(conteudo, ensure_ascii=False, indent=2), encoding="utf-8")
        return relativo

    def ler(self, caminho_relativo: str) -> dict:
        destino = (self._pasta / caminho_relativo).resolve()
        if not destino.is_relative_to((self._pasta / "arquivos").resolve()):
            raise ValueError("Caminho fora da pasta de arquivos.")
        return json.loads(destino.read_text(encoding="utf-8"))

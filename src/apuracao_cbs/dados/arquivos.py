"""Armazém dos JSONs brutos baixados da Receita."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_NOME_SEGURO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _nome(valor: str) -> str:
    if not _NOME_SEGURO.fullmatch(valor) or ".." in valor:
        raise ValueError("Nome de arquivo inválido.")
    return valor


def _nome_do_tiquete(tiquete: str) -> str:
    """Tíquete com caracteres estranhos vira um nome derivado por hash (nunca sai da pasta)."""
    if not tiquete:
        raise ValueError("Tíquete vazio.")
    if _NOME_SEGURO.fullmatch(tiquete) and ".." not in tiquete:
        return tiquete
    return "t-" + hashlib.sha256(tiquete.encode("utf-8")).hexdigest()[:24]


class ArmazemArquivos:
    def __init__(self, pasta: Path) -> None:
        self._pasta = Path(pasta)

    def gravar(self, api: str, tiquete: str, conteudo: dict) -> str:
        texto = json.dumps(conteudo, ensure_ascii=False, indent=2)
        return self.gravar_bruto(api, tiquete, texto.encode("utf-8"))

    def gravar_bruto(self, api: str, tiquete: str, dados: bytes) -> str:
        """Grava os bytes exatamente como vieram da Receita."""
        relativo = f"arquivos/{_nome(api)}/{_nome_do_tiquete(tiquete)}.json"
        destino = self._pasta / relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(dados)
        return relativo

    def ler(self, caminho_relativo: str) -> dict:
        destino = (self._pasta / caminho_relativo).resolve()
        if not destino.is_relative_to((self._pasta / "arquivos").resolve()):
            raise ValueError("Caminho fora da pasta de arquivos.")
        return json.loads(destino.read_text(encoding="utf-8"))

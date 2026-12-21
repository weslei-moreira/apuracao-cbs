"""Credenciais da API: só no Cofre do Windows (ou em memória, nos testes)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

SERVICO = "apuracao-cbs"


@dataclass(frozen=True)
class Credenciais:
    client_id: str
    client_secret: str = field(repr=False)


class Cofre(Protocol):
    def ler(self) -> Credenciais | None: ...
    def gravar(self, credenciais: Credenciais) -> None: ...
    def apagar(self) -> None: ...


class CofreMemoria:
    def __init__(self) -> None:
        self._guardado: Credenciais | None = None

    def ler(self) -> Credenciais | None:
        return self._guardado

    def gravar(self, credenciais: Credenciais) -> None:
        self._guardado = credenciais

    def apagar(self) -> None:
        self._guardado = None


class CofreWindows:
    """Usa o Cofre de Credenciais do Windows pela biblioteca keyring. Cada serviço guarda a sua credencial."""

    def __init__(self, servico: str = SERVICO) -> None:
        self._servico = servico

    def ler(self) -> Credenciais | None:
        import keyring

        cid = keyring.get_password(self._servico, "client_id")
        segredo = keyring.get_password(self._servico, "client_secret")
        if cid is None or segredo is None:
            return None
        return Credenciais(cid, segredo)

    def gravar(self, credenciais: Credenciais) -> None:
        import keyring

        keyring.set_password(self._servico, "client_id", credenciais.client_id)
        keyring.set_password(self._servico, "client_secret", credenciais.client_secret)

    def apagar(self) -> None:
        import keyring

        for chave in ("client_id", "client_secret"):
            try:
                keyring.delete_password(self._servico, chave)
            except keyring.errors.PasswordDeleteError:
                pass

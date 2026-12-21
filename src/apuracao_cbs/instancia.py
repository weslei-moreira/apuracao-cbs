"""Uma execução por pasta de dados: abrir o programa de novo encerra o que já estava aberto.

O anterior não é morto: recebe um pedido (um arquivo na pasta de dados), termina o que está fazendo e sai.
Cortar no meio um pedido de DARF deixaria dúvida se a Receita o recebeu.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

ESPERA = 90.0  # segundos: uma consulta ao Databricks pode levar até 70
_PEDIDO = "encerrar.pedido"


class Instancia:
    def __init__(self, pasta: Path) -> None:
        self._pedido = pasta / _PEDIDO
        # trava exclusiva do SQLite: o sistema solta sozinho se o programa for fechado ou cair
        self._trava = sqlite3.connect(pasta / "instancia.db", timeout=0, isolation_level=None, check_same_thread=False)
        self._fim = threading.Event()

    def _travar(self) -> bool:
        try:
            self._trava.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as erro:
            if "locked" in str(erro):
                return False
            raise
        return True

    def assumir(self, ao_esperar: Callable[[], None], espera: float = ESPERA) -> bool:
        """True quando esta é a única execução; False se a anterior não saiu a tempo."""
        limite, avisou = time.monotonic() + espera, False
        while not self._travar():
            if not avisou:
                ao_esperar()
                avisou = True
            if time.monotonic() >= limite:
                self._pedido.unlink(missing_ok=True)
                return False
            self._pedido.touch()  # a cada volta: outra execução que entrou na frente pode ter apagado
            time.sleep(0.2)
        self._pedido.unlink(missing_ok=True)
        return True

    def vigiar(self, encerrar: Callable[[], None]) -> None:
        def olhar() -> None:
            while not self._fim.wait(0.3):
                if self._pedido.exists():
                    encerrar()
                    return
        threading.Thread(target=olhar, daemon=True).start()

    def soltar(self) -> None:
        self._fim.set()
        self._trava.close()

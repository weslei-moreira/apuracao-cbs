"""Banco SQLite local. Cada chamada abre uma conexão nova (seguro com threads)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS solicitacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    api TEXT NOT NULL,
    ambiente TEXT NOT NULL,
    cnpj_base TEXT NOT NULL,
    tiquete TEXT NOT NULL,
    aberta_em TEXT NOT NULL,          -- ISO 8601 em UTC
    dia TEXT NOT NULL,                -- AAAA-MM-DD em Brasília (UTC-3), para a cota diária
    situacao TEXT NOT NULL DEFAULT 'PENDENTE',
    codigo_erro TEXT,
    mensagem_erro TEXT,
    arquivo TEXT,
    baixada_em TEXT,
    avisos TEXT,
    parametros TEXT,                  -- pedido do DARF (JSON canônico), para evitar duplicidade
    UNIQUE (ambiente, tiquete)
);
CREATE INDEX IF NOT EXISTS ix_solicitacoes_cota ON solicitacoes (ambiente, cnpj_base, api, dia);
CREATE TABLE IF NOT EXISTS esgotadas (
    api TEXT NOT NULL,
    ambiente TEXT NOT NULL,
    cnpj_base TEXT NOT NULL,
    dia TEXT NOT NULL,
    PRIMARY KEY (api, ambiente, cnpj_base, dia)
);
"""


class Banco:
    def __init__(self, caminho: Path) -> None:
        self._caminho = Path(caminho)
        self._caminho.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.conectar()) as con:
            con.executescript(ESQUEMA)
            colunas = {linha["name"] for linha in con.execute("PRAGMA table_info(solicitacoes)")}
            if "parametros" not in colunas:  # banco criado pela etapa 2
                con.execute("ALTER TABLE solicitacoes ADD COLUMN parametros TEXT")
                con.commit()

    def conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self._caminho, timeout=10)
        con.row_factory = sqlite3.Row
        return con

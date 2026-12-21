"""Banco SQLite local. Cada chamada abre uma conexão nova (seguro com threads)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from apuracao_cbs.importacao.esquemas import DATASETS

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
CREATE TABLE IF NOT EXISTS matrizes (
    cod_entidade TEXT PRIMARY KEY,
    raiz TEXT NOT NULL UNIQUE,
    acronimo TEXT NOT NULL
);
"""


def _esquema_importacao() -> str:
    """Tabelas dos arquivos importados da contabilidade (uma por dataset) e o histórico."""
    partes = [
        """CREATE TABLE IF NOT EXISTS importacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset TEXT NOT NULL,
            arquivo TEXT NOT NULL,
            raiz TEXT NOT NULL,
            importada_em TEXT NOT NULL,
            linhas INTEGER NOT NULL,
            substituiu INTEGER NOT NULL DEFAULT 0
        );"""
    ]
    for d in DATASETS.values():
        colunas = ",\n    ".join(f"{c.nome} {c.tipo_sql}" for c in d.colunas)
        partes.append(
            f"CREATE TABLE IF NOT EXISTS imp_{d.nome} (\n    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
            f"    importacao_id INTEGER NOT NULL,\n    raiz TEXT NOT NULL,\n    {colunas}\n);"
        )
        indice = "raiz, competencia" if d.tem_competencia else "raiz"
        partes.append(f"CREATE INDEX IF NOT EXISTS ix_imp_{d.nome} ON imp_{d.nome} ({indice});")
    return "\n".join(partes)


ESQUEMA_RECEBIDO = """
CREATE TABLE IF NOT EXISTS rf_debitos (
    ambiente TEXT NOT NULL, raiz TEXT NOT NULL, chave TEXT NOT NULL, competencia TEXT NOT NULL,
    emitente TEXT, origem INTEGER, documento INTEGER, emissao TEXT, atualizacao TEXT NOT NULL,
    apurado INTEGER NOT NULL DEFAULT 0, saldo_devedor INTEGER NOT NULL DEFAULT 0,
    excedente INTEGER NOT NULL DEFAULT 0, inexigivel INTEGER NOT NULL DEFAULT 0,
    suspenso INTEGER NOT NULL DEFAULT 0, pgto_antecipado INTEGER NOT NULL DEFAULT 0,
    extinto INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ambiente, raiz, chave, competencia)
);
CREATE INDEX IF NOT EXISTS ix_rf_debitos ON rf_debitos (ambiente, raiz, competencia);
CREATE TABLE IF NOT EXISTS rf_creditos (
    ambiente TEXT NOT NULL, raiz TEXT NOT NULL, chave TEXT NOT NULL, competencia TEXT NOT NULL,
    fornecedor TEXT, origem INTEGER, documento INTEGER, emissao TEXT, atualizacao TEXT NOT NULL,
    apurado INTEGER NOT NULL DEFAULT 0, excedente INTEGER NOT NULL DEFAULT 0,
    inapropriavel INTEGER NOT NULL DEFAULT 0, suspenso INTEGER NOT NULL DEFAULT 0,
    prescrito INTEGER NOT NULL DEFAULT 0, a_apropriar INTEGER NOT NULL DEFAULT 0,
    apropriado INTEGER NOT NULL DEFAULT 0, inutilizavel INTEGER NOT NULL DEFAULT 0,
    utilizado INTEGER NOT NULL DEFAULT 0, restabelecido INTEGER NOT NULL DEFAULT 0,
    saldo_credor INTEGER NOT NULL DEFAULT 0, pedido_ressarcimento INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ambiente, raiz, chave, competencia)
);
CREATE INDEX IF NOT EXISTS ix_rf_creditos ON rf_creditos (ambiente, raiz, competencia);
CREATE TABLE IF NOT EXISTS rf_pagamentos (
    ambiente TEXT NOT NULL, raiz TEXT NOT NULL, numero_darf TEXT NOT NULL, tipo INTEGER NOT NULL,
    sequencial INTEGER NOT NULL,
    competencia TEXT NOT NULL, data_arrecadacao TEXT, vencimento TEXT, ni TEXT, chave_dfe TEXT,
    principal INTEGER NOT NULL DEFAULT 0, multa INTEGER NOT NULL DEFAULT 0,
    juros INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ambiente, raiz, numero_darf, tipo, sequencial)
);
CREATE INDEX IF NOT EXISTS ix_rf_pagamentos ON rf_pagamentos (ambiente, raiz, competencia);
CREATE TABLE IF NOT EXISTS rf_recolhimentos (
    ambiente TEXT NOT NULL, raiz TEXT NOT NULL, numero_darf TEXT NOT NULL, sequencial INTEGER NOT NULL,
    competencia TEXT NOT NULL, data_arrecadacao TEXT, vencimento TEXT, ni_fornecedor TEXT, chave_dfe TEXT,
    principal INTEGER NOT NULL DEFAULT 0, multa INTEGER NOT NULL DEFAULT 0,
    juros INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ambiente, raiz, numero_darf, sequencial)
);
CREATE INDEX IF NOT EXISTS ix_rf_recolhimentos ON rf_recolhimentos (ambiente, raiz, competencia);
"""


class Banco:
    def __init__(self, caminho: Path) -> None:
        self._caminho = Path(caminho)
        self._caminho.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.conectar()) as con:
            con.executescript(ESQUEMA)
            con.executescript(_esquema_importacao())
            con.executescript(ESQUEMA_RECEBIDO)
            colunas = {linha["name"] for linha in con.execute("PRAGMA table_info(solicitacoes)")}
            if "parametros" not in colunas:  # banco criado pela etapa 2
                con.execute("ALTER TABLE solicitacoes ADD COLUMN parametros TEXT")
                con.commit()

    def conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self._caminho, timeout=10)
        con.row_factory = sqlite3.Row
        return con

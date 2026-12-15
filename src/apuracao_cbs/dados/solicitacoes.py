"""Solicitações às APIs assíncronas e controle da cota diária."""

from __future__ import annotations

import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.rfb.erros import PedidoDuplicado

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
CAMPOS_ATUALIZAVEIS = {
    "situacao", "codigo_erro", "mensagem_erro", "arquivo", "baixada_em", "avisos",
}


def dia_de(momento: datetime) -> date:
    return momento.astimezone(BRASILIA).date()


@dataclass(frozen=True)
class Solicitacao:
    id: int
    api: str
    ambiente: str
    cnpj_base: str
    tiquete: str
    aberta_em: datetime
    situacao: str
    codigo_erro: str | None
    mensagem_erro: str | None
    arquivo: str | None
    baixada_em: datetime | None
    avisos: str | None
    parametros: str | None = None


def _data(texto: str | None) -> datetime | None:
    return datetime.fromisoformat(texto) if texto else None


def _de_linha(linha) -> Solicitacao:
    return Solicitacao(
        id=linha["id"], api=linha["api"], ambiente=linha["ambiente"],
        cnpj_base=linha["cnpj_base"], tiquete=linha["tiquete"],
        aberta_em=_data(linha["aberta_em"]), situacao=linha["situacao"],
        codigo_erro=linha["codigo_erro"], mensagem_erro=linha["mensagem_erro"],
        arquivo=linha["arquivo"], baixada_em=_data(linha["baixada_em"]),
        avisos=linha["avisos"], parametros=linha["parametros"],
    )


def _utc(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).isoformat()


class RepositorioSolicitacoes:
    def __init__(self, banco: Banco) -> None:
        self._banco = banco

    def criar(
        self, api: str, ambiente: str, cnpj_base: str, tiquete: str, aberta_em: datetime,
        parametros: str | None = None,
    ) -> Solicitacao:
        with closing(self._banco.conectar()) as con, con:
            con.execute(
                "INSERT OR IGNORE INTO solicitacoes (api, ambiente, cnpj_base, tiquete, aberta_em, dia, parametros)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (api, ambiente, cnpj_base, tiquete, _utc(aberta_em), dia_de(aberta_em).isoformat(), parametros),
            )
            linha = con.execute(
                "SELECT * FROM solicitacoes WHERE ambiente = ? AND tiquete = ?", (ambiente, tiquete)
            ).fetchone()
        return _de_linha(linha)

    def reservar(
        self, api: str, ambiente: str, cnpj_base: str, momento: datetime, limite: int,
        parametros: str | None = None, unico_por_parametros: bool = False,
    ) -> Solicitacao | None:
        """Reserva, de forma atômica, uma vaga da cota do dia. None se não houver vaga."""
        dia = dia_de(momento).isoformat()
        con = self._banco.conectar()
        con.isolation_level = None  # transação manual
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                esgotada = con.execute(
                    "SELECT 1 FROM esgotadas WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND dia = ?",
                    (api, ambiente, cnpj_base, dia),
                ).fetchone()
                usadas = con.execute(
                    "SELECT COUNT(*) FROM solicitacoes WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND dia = ?",
                    (api, ambiente, cnpj_base, dia),
                ).fetchone()[0]
                if unico_por_parametros and parametros is not None and con.execute(
                    "SELECT 1 FROM solicitacoes WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND parametros = ?"
                    " AND (situacao IN ('RESERVADA', 'PENDENTE', 'EM_PROCESSAMENTO', 'INCERTA')"
                    "      OR (situacao = 'CONCLUIDA' AND arquivo IS NULL"
                    "          AND COALESCE(avisos, '') NOT LIKE '%arquivo_expirado%')) LIMIT 1",
                    (api, ambiente, cnpj_base, parametros),
                ).fetchone():
                    raise PedidoDuplicado(
                        "Já existe um pedido igual em andamento (ou de resultado incerto). "
                        "Aguarde a resposta ou confira no portal antes de gerar outro."
                    )
                if esgotada or usadas >= limite:
                    con.execute("ROLLBACK")
                    return None
                tiquete = f"RESERVA-{uuid.uuid4().hex}"
                con.execute(
                    "INSERT INTO solicitacoes (api, ambiente, cnpj_base, tiquete, aberta_em, dia, situacao, parametros)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'RESERVADA', ?)",
                    (api, ambiente, cnpj_base, tiquete, _utc(momento), dia, parametros),
                )
                linha = con.execute(
                    "SELECT * FROM solicitacoes WHERE ambiente = ? AND tiquete = ?", (ambiente, tiquete)
                ).fetchone()
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        finally:
            con.close()
        return _de_linha(linha)

    def pendente_igual(self, api: str, ambiente: str, cnpj_base: str, parametros: str) -> bool:
        """Há um pedido idêntico ainda em andamento (ou de resultado incerto)?"""
        with closing(self._banco.conectar()) as con:
            return con.execute(
                "SELECT 1 FROM solicitacoes WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND parametros = ?"
                " AND (situacao IN ('RESERVADA', 'PENDENTE', 'EM_PROCESSAMENTO', 'INCERTA')"
                "      OR (situacao = 'CONCLUIDA' AND arquivo IS NULL"
                "          AND COALESCE(avisos, '') NOT LIKE '%arquivo_expirado%')) LIMIT 1",
                (api, ambiente, cnpj_base, parametros),
            ).fetchone() is not None

    def confirmar_reserva(self, id: int, tiquete: str) -> Solicitacao:
        with closing(self._banco.conectar()) as con, con:
            con.execute(
                "UPDATE solicitacoes SET tiquete = ?, situacao = 'PENDENTE' WHERE id = ? AND situacao = 'RESERVADA'",
                (tiquete, id),
            )
        return self.obter(id)  # type: ignore[return-value]

    def liberar(self, id: int) -> None:
        """Desfaz uma reserva (consulta que a Receita não aceitou). Só apaga reservas."""
        with closing(self._banco.conectar()) as con, con:
            con.execute("DELETE FROM solicitacoes WHERE id = ? AND situacao = 'RESERVADA'", (id,))

    def descartar(self, id: int) -> Solicitacao:
        """O usuário conferiu no portal que não houve DARF: libera o pedido travado (INCERTA ou RESERVADA)."""
        with closing(self._banco.conectar()) as con, con:
            con.execute(
                "UPDATE solicitacoes SET situacao = 'DESCARTADA' WHERE id = ? AND situacao IN ('INCERTA', 'RESERVADA')",
                (id,),
            )
        return self.obter(id)  # type: ignore[return-value]

    def marcar_incerta(self, id: int, aviso: str) -> Solicitacao:
        """A Receita pode ter aceitado a consulta sem que a resposta chegasse: a vaga continua gasta."""
        with closing(self._banco.conectar()) as con, con:
            con.execute(
                "UPDATE solicitacoes SET situacao = 'INCERTA', avisos = ? WHERE id = ? AND situacao = 'RESERVADA'",
                (aviso, id),
            )
        return self.obter(id)  # type: ignore[return-value]

    def obter(self, id: int) -> Solicitacao | None:
        with closing(self._banco.conectar()) as con:
            linha = con.execute("SELECT * FROM solicitacoes WHERE id = ?", (id,)).fetchone()
        return _de_linha(linha) if linha else None

    def listar(self, ambiente: str, cnpj_base: str, api: str | None = None, limite: int = 100) -> list[Solicitacao]:
        sql = "SELECT * FROM solicitacoes WHERE ambiente = ? AND cnpj_base = ?"
        parametros: list = [ambiente, cnpj_base]
        if api:
            sql += " AND api = ?"
            parametros.append(api)
        sql += " ORDER BY aberta_em DESC, id DESC LIMIT ?"
        parametros.append(limite)
        with closing(self._banco.conectar()) as con:
            return [_de_linha(l) for l in con.execute(sql, parametros).fetchall()]

    def pendentes(self, ambiente: str, cnpj_base: str) -> list[Solicitacao]:
        with closing(self._banco.conectar()) as con:
            linhas = con.execute(
                "SELECT * FROM solicitacoes WHERE ambiente = ? AND cnpj_base = ?"
                " AND (situacao IN ('PENDENTE', 'EM_PROCESSAMENTO')"
                "      OR (situacao = 'CONCLUIDA' AND arquivo IS NULL"
                "          AND COALESCE(avisos, '') NOT LIKE '%arquivo_expirado%'))"
                " ORDER BY id",
                (ambiente, cnpj_base),
            ).fetchall()
        return [_de_linha(l) for l in linhas]

    def atualizar(self, id: int, **campos) -> Solicitacao:
        desconhecidos = set(campos) - CAMPOS_ATUALIZAVEIS
        if desconhecidos:
            raise ValueError(f"Campos não atualizáveis: {sorted(desconhecidos)}")
        valores = {k: (_utc(v) if isinstance(v, datetime) else v) for k, v in campos.items()}
        if valores:
            atribuicoes = ", ".join(f"{k} = ?" for k in valores)
            with closing(self._banco.conectar()) as con, con:
                con.execute(f"UPDATE solicitacoes SET {atribuicoes} WHERE id = ?", [*valores.values(), id])
        return self.obter(id)  # type: ignore[return-value]

    def contar_do_dia(self, api: str, ambiente: str, cnpj_base: str, dia: date) -> int:
        with closing(self._banco.conectar()) as con:
            return con.execute(
                "SELECT COUNT(*) FROM solicitacoes WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND dia = ?",
                (api, ambiente, cnpj_base, dia.isoformat()),
            ).fetchone()[0]

    def marcar_esgotada(self, api: str, ambiente: str, cnpj_base: str, dia: date) -> None:
        with closing(self._banco.conectar()) as con, con:
            con.execute(
                "INSERT OR IGNORE INTO esgotadas (api, ambiente, cnpj_base, dia) VALUES (?, ?, ?, ?)",
                (api, ambiente, cnpj_base, dia.isoformat()),
            )

    def esta_esgotada(self, api: str, ambiente: str, cnpj_base: str, dia: date) -> bool:
        with closing(self._banco.conectar()) as con:
            return con.execute(
                "SELECT 1 FROM esgotadas WHERE api = ? AND ambiente = ? AND cnpj_base = ? AND dia = ?",
                (api, ambiente, cnpj_base, dia.isoformat()),
            ).fetchone() is not None

    def ultima_concluida(self, api: str, ambiente: str, cnpj_base: str) -> datetime | None:
        with closing(self._banco.conectar()) as con:
            linha = con.execute(
                "SELECT MAX(aberta_em) FROM solicitacoes WHERE api = ? AND ambiente = ? AND cnpj_base = ?"
                " AND situacao = 'CONCLUIDA'",
                (api, ambiente, cnpj_base),
            ).fetchone()
        return _data(linha[0])

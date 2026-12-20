"""Ingestão dos arquivos baixados da Receita (débitos, créditos, pagamentos, recolhimentos).

Cada arquivo é incremental (só o que mudou nos últimos 8 dias): por isso o armazenamento é um
upsert por chave natural, em que a atualização mais nova vence. Valores em centavos inteiros.
"""

from __future__ import annotations

import re
from contextlib import closing
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from apuracao_cbs.dados.banco import Banco

TABELAS = {
    "debitos": "rf_debitos", "creditos": "rf_creditos",
    "pagamentos": "rf_pagamentos", "recolhimentos": "rf_recolhimentos",
}
PA = re.compile(r"(0[1-9]|1[0-2])/([0-9]{4})")
CHAVE_44 = re.compile(r"[0-9]{6}[0-9A-Z]{12}[0-9]{26}")  # CNPJ nas posições 7 a 20 pode ser alfanumérico
# NFS-e (leiaute nacional): posição 9 = tipo de inscrição (1 = CPF, 2 = CNPJ); inscrição nas posições 10 a 23
CHAVE_NFSE_50 = re.compile(r"[0-9]{8}[12][0-9A-Z]{14}[0-9]{27}")


class ArquivoDeOutraRaiz(Exception):
    """O campo `ni` do arquivo não é a raiz configurada."""


@dataclass(frozen=True)
class ResultadoIngestao:
    lidos: int
    gravados: int
    ignorados: int
    falhas: int = 0  # arquivos inteiros que não puderam ser lidos (só em reconstruir)


def _centavos(valor: Any) -> int:
    if valor is None or isinstance(valor, bool):
        raise ValueError("valor ausente")
    try:
        d = Decimal(str(valor))
    except InvalidOperation:
        raise ValueError("valor inválido") from None
    if not d.is_finite():
        raise ValueError("valor inválido")
    return int((d * 100).to_integral_value())


def _opcional(grupo: dict, campo: str) -> int:
    return _centavos(grupo[campo]) if grupo.get(campo) is not None else 0


def _competencia(pa: Any) -> str:
    m = PA.fullmatch(pa) if isinstance(pa, str) else None
    if not m:
        raise ValueError("período inválido")
    return f"{m.group(2)}-{m.group(1)}"


def _utc(texto: Any) -> str:
    momento = datetime.fromisoformat(str(texto).replace("Z", "+00:00"))
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(timezone.utc).isoformat()


def _terceiro_da_chave(chave: str) -> str | None:
    """CNPJ do emitente, lido da chave. NF-e/NFC-e/CT-e (44): posições 7 a 20.
    NFS-e (50): posições 10 a 23, só quando a posição 9 é "2" (CNPJ); se for CPF, não há CNPJ e devolve None."""
    if CHAVE_44.fullmatch(chave):
        return chave[6:20]
    if CHAVE_NFSE_50.fullmatch(chave) and chave[8] == "2":
        return chave[9:23]
    return None


class Recebido:
    def __init__(self, banco: Banco, ambiente: str) -> None:
        self._banco = banco
        self._ambiente = ambiente  # produção restrita (testes) e produção nunca se misturam

    def listar(self, api: str, raiz: str) -> list[dict[str, Any]]:
        if api not in TABELAS:
            raise ValueError(f"API desconhecida: {api}")
        with closing(self._banco.conectar()) as con:
            return [dict(l) for l in con.execute(
                f"SELECT * FROM {TABELAS[api]} WHERE ambiente = ? AND raiz = ? ORDER BY 3, 4, 5",
                (self._ambiente, raiz))]

    def ingerir(self, api: str, raiz: str, conteudo: dict) -> ResultadoIngestao:
        with closing(self._banco.conectar()) as con, con:
            return self._ingerir_em(con, api, raiz, conteudo)

    def reconstruir(self, raiz: str, itens: Iterable[tuple[str, Any]]) -> ResultadoIngestao:
        """Apaga o que há para a raiz neste ambiente e reaplica os arquivos, tudo numa transação.
        Arquivo ilegível é contado em `falhas` e pulado; erro inesperado desfaz tudo."""
        lidos = gravados = ignorados = falhas = 0
        with closing(self._banco.conectar()) as con, con:
            for tabela in TABELAS.values():
                con.execute(f"DELETE FROM {tabela} WHERE ambiente = ? AND raiz = ?", (self._ambiente, raiz))
            for api, conteudo in itens:
                try:
                    r = self._ingerir_em(con, api, raiz, conteudo)
                except (ArquivoDeOutraRaiz, AttributeError, TypeError, ValueError):
                    falhas += 1
                    continue
                lidos += r.lidos
                gravados += r.gravados
                ignorados += r.ignorados
        return ResultadoIngestao(lidos, gravados, ignorados, falhas)

    def _ingerir_em(self, con, api: str, raiz: str, conteudo: Any) -> ResultadoIngestao:
        if api not in TABELAS:
            raise ValueError(f"API desconhecida: {api}")
        if not isinstance(conteudo, dict):
            raise ValueError("O arquivo não é um objeto JSON.")
        if str(conteudo.get("ni", "")) != raiz:  # o schema exige `ni`: ausente também é recusado
            raise ArquivoDeOutraRaiz("O arquivo não é da raiz de CNPJ configurada.")
        linhas, ignorados = getattr(self, f"_ler_{api}")(conteudo)
        gravados = sum(self._gravar(con, api, raiz, l) for l in linhas)
        return ResultadoIngestao(len(linhas) + ignorados, gravados, ignorados)

    # ---- leitura (tolerante: item ruim é contado e pulado) -----------------------------
    def _ler_debitos(self, c: dict):
        linhas, ignorados = [], 0
        for apuracao in c.get("apuracao") or []:
            for d in (apuracao.get("debitos") or []) if isinstance(apuracao, dict) else []:
                try:
                    cbs = d["cbs"]
                    linhas.append({
                        "chave": str(d["chave"]), "competencia": _competencia(apuracao.get("pa")),
                        "emitente": _terceiro_da_chave(str(d["chave"])), "origem": d.get("origem"),
                        "documento": d.get("documento"), "emissao": d.get("emissao"),
                        "atualizacao": _utc(d["atualizacao"]),
                        "apurado": _centavos(cbs["apurado"]), "saldo_devedor": _centavos(cbs["saldoDevedor"]),
                        "excedente": _opcional(cbs, "excedente"), "inexigivel": _opcional(cbs, "inexigivel"),
                        "suspenso": _opcional(cbs, "suspenso"), "pgto_antecipado": _opcional(cbs, "pgtoAntecipado"),
                        "extinto": _opcional(cbs, "extinto"),
                    })
                except (KeyError, TypeError, ValueError, AttributeError):
                    ignorados += 1
        return linhas, ignorados

    def _ler_creditos(self, c: dict):
        linhas, ignorados = [], 0
        for apuracao in c.get("apuracao") or []:
            for d in (apuracao.get("creditos") or []) if isinstance(apuracao, dict) else []:
                try:
                    cbs = d["cbs"]
                    apr = cbs["apropriacao"]
                    uso = apr["utilizacao"]
                    nao = uso["naoUtilizado"]
                    linhas.append({
                        "chave": str(d["chave"]), "competencia": _competencia(apuracao.get("pa")),
                        "fornecedor": _terceiro_da_chave(str(d["chave"])), "origem": d.get("origem"),
                        "documento": d.get("documento"), "emissao": d.get("emissao"),
                        "atualizacao": _utc(d["atualizacao"]),
                        "apurado": _centavos(cbs["apurado"]), "excedente": _opcional(cbs, "excedente"),
                        "inapropriavel": _opcional(apr, "inapropriavel"), "suspenso": _opcional(apr, "suspenso"),
                        "prescrito": _opcional(apr, "prescrito"), "a_apropriar": _opcional(apr, "aApropriar"),
                        "apropriado": _opcional(apr, "apropriado"), "inutilizavel": _opcional(uso, "inutilizavel"),
                        "utilizado": _opcional(uso, "utilizado"), "restabelecido": _opcional(uso, "restabelecido"),
                        "saldo_credor": _centavos(nao["saldoCredor"]),
                        "pedido_ressarcimento": _opcional(nao, "pedidoRessarcimento"),
                    })
                except (KeyError, TypeError, ValueError, AttributeError):
                    ignorados += 1
        return linhas, ignorados

    def _ler_pagamentos(self, c: dict):
        linhas, ignorados = [], 0
        for bloco in c.get("apuracao") or []:
            if not isinstance(bloco, dict):
                ignorados += 1
                continue
            for p in bloco.get("pagamentos") or []:
                if not isinstance(p, dict) or p.get("tipo") not in (1, 2):
                    ignorados += 1
                    continue
                for comp in p.get("composicao") or []:
                    try:
                        linhas.append({
                            "numero_darf": str(p["numeroDARF"]), "tipo": int(p["tipo"]),
                            "sequencial": int(comp["sequencial"]), "competencia": _competencia(comp.get("pa")),
                            "data_arrecadacao": bloco.get("dataArrecadacao"), "vencimento": comp.get("vencimento"),
                            "ni": p.get("niContribuinte") or p.get("niAdquirente"), "chave_dfe": comp.get("chaveDFE"),
                            "principal": _centavos(comp["principal"]), "multa": _centavos(comp["multa"]),
                            "juros": _centavos(comp["juros"]), "total": _centavos(comp["total"]),
                        })
                    except (KeyError, TypeError, ValueError):
                        ignorados += 1
        return linhas, ignorados

    def _ler_recolhimentos(self, c: dict):
        linhas, ignorados = [], 0
        for bloco in c.get("apuracao") or []:
            if not isinstance(bloco, dict):
                ignorados += 1
                continue
            for p in bloco.get("pagamentos") or []:
                if not isinstance(p, dict):
                    ignorados += 1
                    continue
                for comp in p.get("composicao") or []:
                    try:
                        linhas.append({
                            "numero_darf": str(p["numeroDARF"]), "sequencial": int(comp["sequencial"]),
                            "competencia": _competencia(comp.get("pa")),
                            "data_arrecadacao": bloco.get("dataArrecadacao"), "vencimento": comp.get("vencimento"),
                            "ni_fornecedor": comp.get("niFornecedor"), "chave_dfe": comp.get("chaveDFE"),
                            "principal": _centavos(comp["principal"]), "multa": _centavos(comp["multa"]),
                            "juros": _centavos(comp["juros"]), "total": _centavos(comp["total"]),
                        })
                    except (KeyError, TypeError, ValueError):
                        ignorados += 1
        return linhas, ignorados

    # ---- gravação ---------------------------------------------------------------------
    def _gravar(self, con, api: str, raiz: str, linha: dict[str, Any]) -> int:
        tabela = TABELAS[api]
        colunas = ["ambiente", "raiz", *linha]
        marcas = ", ".join("?" for _ in colunas)
        valores = [self._ambiente, raiz, *linha.values()]
        if api in ("debitos", "creditos"):
            chave_pk = "ambiente, raiz, chave, competencia"
            atualiza = ", ".join(f"{c} = excluded.{c}" for c in linha if c not in ("chave", "competencia"))
            sql = (f"INSERT INTO {tabela} ({', '.join(colunas)}) VALUES ({marcas}) "
                   f"ON CONFLICT({chave_pk}) DO UPDATE SET {atualiza} WHERE excluded.atualizacao >= {tabela}.atualizacao")
        else:
            pk = ("ambiente, raiz, numero_darf, tipo, sequencial" if api == "pagamentos"
                  else "ambiente, raiz, numero_darf, sequencial")
            chaves = set(pk.replace(" ", "").split(","))
            atualiza = ", ".join(f"{c} = excluded.{c}" for c in colunas if c not in chaves)
            sql = f"INSERT INTO {tabela} ({', '.join(colunas)}) VALUES ({marcas}) ON CONFLICT({pk}) DO UPDATE SET {atualiza}"
        return con.execute(sql, valores).rowcount

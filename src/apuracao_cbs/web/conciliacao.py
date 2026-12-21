"""Telas de cadastro dos estabelecimentos e de conciliação (Receita x contabilidade)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.conciliacao.atribuicao import ROTULOS, cadastro, debitos_por_filial
from apuracao_cbs.conciliacao.conciliar import BASES_CREDITO, conciliar
from apuracao_cbs.config.configuracao import Configuracao, carregar_configuracao
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import BRASILIA, RepositorioSolicitacoes
from apuracao_cbs.importacao.servico import ServicoImportacao
from apuracao_cbs.jobs.servico import ServicoConsultas
from apuracao_cbs.recebido.ingestao import Recebido

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def reais(centavos: int | None) -> str:
    if centavos is None:
        return ""
    texto = f"{Decimal(centavos) / 100:,.2f}"
    return texto.replace(",", "#").replace(".", ",").replace("#", ".")  # formato contábil, sem "R$"


_jinja.filters["reais"] = reais
SITUACOES = {
    "confere": "confere", "diferenca": "diferença", "so_receita": "só na Receita",
    "so_contabilidade": "só na contabilidade", "informativo": "informativo",
    "parcial": "diferença possível: há débitos sem filial identificável neste mês",
}
TEMAS = {
    "debitos": "Débitos", "creditos": "Créditos", "pagamentos": "Pagamentos seus (PCONT)",
    "pagamentos_adquirentes": "Pagamentos de adquirentes que extinguem seus débitos (RAD)",
    "recolhimentos_proprios": "Recolhimentos seus como adquirente (RAD)",
    "estornos": "Estornos lançados na contabilidade (sem tema definido)",
}
APIS_ROTULO = {"debitos": "Débitos", "creditos": "Créditos", "pagamentos": "Pagamentos", "recolhimentos": "Recolhimentos"}
CNPJ_14 = re.compile(r"[0-9A-Za-z]{14}")


def registrar_conciliacao(app: FastAPI, pasta_dados: Path, exigir_csrf: Callable[..., None],
                          relogio: Callable[[], datetime]) -> None:
    banco = Banco(pasta_dados / "dados.db")
    importacao = ServicoImportacao(banco)

    repositorio = RepositorioSolicitacoes(banco)

    def raiz() -> str | None:
        config = carregar_configuracao(pasta_dados)
        return config.cnpj_base if config else None

    def ambiente() -> str | None:
        config = carregar_configuracao(pasta_dados)
        return config.ambiente.value if config else None

    # ---------------- estabelecimentos ----------------
    def pagina_cadastro(status: int = 200, erro: str | None = None, sucesso: str | None = None) -> HTMLResponse:
        r = raiz()
        linhas = importacao.ler("estabelecimentos", r) if r else []
        contexto = {
            "configurado": r is not None, "csrf_token": app.state.csrf_token, "erro": erro, "sucesso": sucesso,
            "estabelecimentos": linhas,
            "com_comercio": sum(1 for l in linhas if l["vende"] == "S"),
            "sem_comercio": sum(1 for l in linhas if l["vende"] != "S"),
        }
        return HTMLResponse(_jinja.get_template("estabelecimentos.html").render(**contexto), status_code=status)

    @app.get("/estabelecimentos", response_class=HTMLResponse)
    def ver_cadastro(salvo: str = "", novas: str = "", atualizadas: str = ""):
        if all(n.isascii() and n.isdigit() for n in (novas, atualizadas)):  # veio da importação do Databricks
            return pagina_cadastro(sucesso=(
                f"Do Databricks: {int(novas)} incluído(s) e {int(atualizadas)} atualizado(s). "
                "Confira tipo, “vende” e o enquadramento de imunidade."))
        return pagina_cadastro(sucesso="Cadastro atualizado." if salvo == "1" else None)

    @app.post("/estabelecimentos/{cnpj}", response_class=HTMLResponse)
    def editar(
        request: Request, cnpj: str,
        nome: str = Form(""), tipo: str = Form(""), vende: str = Form(""),
        enquadramento_imunidade: str = Form(""), ativo: str = Form(""), csrf_token: str = Form(""),
    ):
        exigir_csrf(request, csrf_token)
        r = raiz()
        if r is None or not CNPJ_14.fullmatch(cnpj):
            raise HTTPException(404, "Estabelecimento não encontrado.")
        try:
            erros = importacao.atualizar_estabelecimento(r, cnpj, {
                "nome": nome, "tipo": tipo, "vende": vende,
                "enquadramento_imunidade": enquadramento_imunidade, "ativo": ativo})
        except LookupError:
            raise HTTPException(404, "Estabelecimento não encontrado.") from None
        if erros:
            return pagina_cadastro(422, erro="; ".join(f"{e.coluna}: {e.mensagem}" for e in erros))
        return RedirectResponse("/estabelecimentos?salvo=1", status_code=303)

    # ---------------- conciliação ----------------
    @app.get("/conciliacao", response_class=HTMLResponse)
    def ver_conciliacao(base: str = "apropriado", reprocessado: str = ""):
        r = raiz()
        base = base if base in BASES_CREDITO else "apropriado"
        contexto: dict = {"configurado": r is not None, "csrf_token": app.state.csrf_token, "base": base,
                          "bases": BASES_CREDITO, "situacoes": SITUACOES, "temas": TEMAS, "sucesso": None}
        if reprocessado.isascii() and reprocessado.isdigit():
            contexto["sucesso"] = f"Arquivos reprocessados: {int(reprocessado)} registro(s) processado(s)."
        if r is not None:
            amb = ambiente()
            nomes = cadastro(banco, r)
            resultado = conciliar(banco, r, amb, base_credito=base)
            ultimas = []
            for api, rotulo in APIS_ROTULO.items():
                quando = repositorio.ultima_concluida(api, amb, r)
                ultimas.append((rotulo, quando.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M") if quando else None))
            contexto.update(
                resumo=resultado.resumo, por_filial=resultado.por_filial, nomes=nomes, ultimas=ultimas,
                atribuicao=debitos_por_filial(banco, r, amb), rotulos=ROTULOS)
        return HTMLResponse(_jinja.get_template("conciliacao.html").render(**contexto))

    @app.post("/conciliacao/reprocessar")
    def reprocessar(request: Request, csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        r = raiz()
        gravados = 0
        if r is not None:
            config = carregar_configuracao(pasta_dados)
            svc = ServicoConsultas(config, None, repositorio, ArmazemArquivos(pasta_dados),  # type: ignore[arg-type]
                                   relogio, recebido=Recebido(banco, config.ambiente.value))
            gravados = svc.reprocessar().gravados
        return RedirectResponse(f"/conciliacao?reprocessado={gravados}", status_code=303)

"""Rotas e tela das consultas assíncronas (débitos, créditos, pagamentos, recolhimentos)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from urllib.parse import quote
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.config.cofre import Cofre, Credenciais
from apuracao_cbs.config.configuracao import Configuracao, carregar_configuracao
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import BRASILIA, RepositorioSolicitacoes
from apuracao_cbs.jobs.servico import APIS_DE_CONSULTA, ServicoConsultas
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.erros import (
    CotaExcedida,
    CredenciaisAusentes,
    CredenciaisRecusadas,
    ErroApuracao,
)

ROTULOS = {
    "debitos": "Débitos",
    "creditos": "Créditos",
    "pagamentos": "Pagamentos",
    "recolhimentos": "Recolhimentos",
}

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def _mensagem(erro: ErroApuracao) -> str:
    if isinstance(erro, CotaExcedida):
        return "A cota de hoje desta consulta acabou (4 por dia, por API). Ela zera à meia-noite."
    if isinstance(erro, (CredenciaisAusentes, CredenciaisRecusadas)):
        return "A Receita recusou a credencial. Confira a configuração."
    return "Não foi possível falar com a Receita agora. Verifique a internet e tente de novo."


def registrar_consultas(
    app: FastAPI,
    pasta_dados: Path,
    cofre: Cofre,
    cliente_para: Callable[[Configuracao, Credenciais], ClienteReceita],
    exigir_csrf: Callable[..., None],
    relogio: Callable[[], datetime],
) -> None:
    banco = Banco(pasta_dados / "dados.db")
    repo = RepositorioSolicitacoes(banco)
    armazem = ArmazemArquivos(pasta_dados)

    def servico() -> ServicoConsultas | None:
        config = carregar_configuracao(pasta_dados)
        credenciais = cofre.ler()
        if config is None or credenciais is None:
            return None
        return ServicoConsultas(config, cliente_para(config, credenciais), repo, armazem, relogio)

    def pagina(status: int = 200, erro: str | None = None, sucesso: str | None = None) -> HTMLResponse:
        svc = servico()
        contexto: dict = {"erro": erro, "sucesso": sucesso, "csrf_token": app.state.csrf_token, "configurado": svc is not None}
        if svc is not None:
            agora = relogio()
            contexto["cotas"] = [(api, ROTULOS[api], svc.cota(api)) for api in APIS_DE_CONSULTA]
            contexto["avisos"] = [
                (ROTULOS[api], dias) for api, dias in svc.avisos_de_rotina().items()
            ]
            contexto["solicitacoes"] = [
                {
                    "rotulo": ROTULOS.get(s.api, s.api),
                    "aberta_em": s.aberta_em.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M"),
                    "tiquete": s.tiquete,
                    "situacao": s.situacao,
                    "arquivo": s.arquivo,
                    "detalhe": s.mensagem_erro or s.avisos or "",
                }
                for s in svc.recentes()
            ]
            contexto["agora"] = agora.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M")
        html = _jinja.get_template("consultas.html").render(**contexto)
        return HTMLResponse(html, status_code=status)

    @app.get("/consultas", response_class=HTMLResponse)
    def ver_consultas(aberta: str = ""):
        if aberta:
            return pagina(
                sucesso=f"Consulta aberta. Tíquete {aberta[:60]}. A Receita pode levar até 4 horas."
            )
        return pagina()

    @app.post("/consultas/atualizar")
    def atualizar(request: Request):
        exigir_csrf(request)
        svc = servico()
        if svc is None:
            return JSONResponse({"ok": False, "mensagem": "Configure a conexão antes."})
        try:
            atualizadas = svc.atualizar_pendentes()
        except ErroApuracao as erro:
            return JSONResponse({"ok": False, "mensagem": _mensagem(erro)})
        return JSONResponse({"ok": True, "atualizadas": len(atualizadas)})

    @app.post("/consultas/{api}", response_class=HTMLResponse)
    def abrir(request: Request, api: str, confirmar: str = Form(""), csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        if api not in APIS_DE_CONSULTA:
            return pagina(422, erro="Consulta desconhecida.")
        svc = servico()
        if svc is None:
            return pagina(422, erro="Configure a conexão antes de consultar.")
        if confirmar != "sim":
            return pagina(422, erro="Confirme que deseja gastar uma consulta da cota de hoje.")
        try:
            solicitacao = svc.abrir(api)
        except CotaExcedida as erro:
            return pagina(409, erro=_mensagem(erro))
        except ErroApuracao as erro:
            return pagina(502, erro=_mensagem(erro))
        # Redireciona (POST/Redirect/GET): recarregar a página não gasta outra consulta.
        return RedirectResponse(f"/consultas?aberta={quote(solicitacao.tiquete)}", status_code=303)

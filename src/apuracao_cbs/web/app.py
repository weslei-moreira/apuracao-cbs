"""Aplicação web local: configuração e teste de conexão."""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timezone
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from apuracao_cbs.config.cofre import Cofre, CofreMemoria, Credenciais
from apuracao_cbs.config.matrizes import Matrizes
from apuracao_cbs.config.configuracao import (
    Ambiente,
    Configuracao,
    carregar_configuracao,
    salvar_configuracao,
)
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.web.conciliacao import registrar_conciliacao
from apuracao_cbs.web.consultas import registrar_consultas
from apuracao_cbs.web.darf import registrar_darf
from apuracao_cbs.web.matrizes import registrar_matrizes
from apuracao_cbs.web.databricks import contexto_da_conexao, registrar_databricks
from apuracao_cbs.web.importar import registrar_importar
from apuracao_cbs.web.simulador import registrar_simulador
from apuracao_cbs.rfb.erros import (
    CredenciaisAusentes,
    CredenciaisRecusadas,
    ErroApuracao,
    LimiteToken,
)

FabricaCliente = Callable[[Configuracao, Credenciais], ClienteReceita]

_ambiente_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)

MENSAGENS_OK = {
    "salva": "Configuração salva.",
    "databricks": "Conexão com o Databricks salva. Use “Testar o Databricks” para conferir.",
    "databricks-removida": "Conexão com o Databricks removida deste computador.",
    "matriz": "Matriz salva.",
    "matriz-inexistente": "Essa matriz já não estava na lista (talvez tenha sido removida em outra aba).",
    "matriz-removida": "Matriz removida da lista. As entidades já importadas continuam no cadastro.",
}


def criar_app(
    pasta_dados: Path,
    cofre: Cofre,
    fabrica_cliente: FabricaCliente,
    relogio: Callable[[], datetime] | None = None,
    chave_acesso: str | None = None,
    cofre_databricks: Cofre | None = None,
    transporte_databricks: httpx.BaseTransport | None = None,
) -> FastAPI:
    matrizes = Matrizes(Banco(pasta_dados / "dados.db"))
    cofre_dbx = cofre_databricks if cofre_databricks is not None else CofreMemoria()
    app = FastAPI(title="Apuração CBS", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.state.csrf_token = secrets.token_urlsafe(32)

    if chave_acesso:
        @app.middleware("http")
        async def exigir_chave_de_acesso(request: Request, call_next):
            """Só quem abriu o programa (e recebeu a chave desta execução) usa a tela: outro usuário do
            mesmo computador, mesmo chamando 127.0.0.1, recebe 403. A chave vira cookie HttpOnly."""
            enviada = request.query_params.get("chave")
            if enviada is not None:
                if not hmac.compare_digest(enviada.encode(), chave_acesso.encode()):
                    return PlainTextResponse("Acesso negado.", status_code=403)
                resto = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "chave"])
                resposta = RedirectResponse(request.url.path + (f"?{resto}" if resto else ""), status_code=303)
                resposta.set_cookie("acesso", chave_acesso, httponly=True, samesite="strict", path="/")
                return resposta
            if not hmac.compare_digest(request.cookies.get("acesso", "").encode(), chave_acesso.encode()):
                return PlainTextResponse(
                    "Acesso negado. Abra o programa pelo atalho ou pelo endereço que ele mostra na janela.",
                    status_code=403)
            return await call_next(request)
    clientes: dict[tuple, ClienteReceita] = {}

    def cliente_para(config: Configuracao, cred: Credenciais) -> ClienteReceita:
        # Um cliente (e seu cache de token) por combinação de ambiente, CNPJ e credencial.
        chave = (config.ambiente, config.cnpj_base, cred.client_id, cred.client_secret)
        if chave not in clientes:
            clientes.clear()
            clientes[chave] = fabrica_cliente(config, cred)
        return clientes[chave]

    def exigir_origem_e_token(request: Request, token_do_formulario: str = "") -> None:
        """Bloqueia POST vindo de outra página (CSRF): origem local e token da sessão."""
        origem = request.headers.get("origin")
        if origem and urlparse(origem).hostname not in ("127.0.0.1", "localhost"):
            raise HTTPException(403, "Origem não permitida.")
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            raise HTTPException(403, "Origem não permitida.")
        enviado = request.headers.get("x-csrf-token") or token_do_formulario
        if not hmac.compare_digest(enviado.encode(), app.state.csrf_token.encode()):
            raise HTTPException(403, "Token de segurança ausente ou inválido. Recarregue a página.")

    def pagina(status: int = 200, erro: str | None = None, sucesso: str | None = None, **dados):
        config = carregar_configuracao(pasta_dados)
        salvo = cofre.ler()
        contexto = {
            "ambiente": dados.get("ambiente") or (config.ambiente.value if config else Ambiente.PRODUCAO_RESTRITA.value),
            "cnpj_base": dados.get("cnpj_base") if dados.get("cnpj_base") is not None else (config.cnpj_base if config else ""),
            "client_id": dados.get("client_id") or (salvo.client_id if salvo else ""),
            "credencial_salva": salvo is not None,
            "erro": erro,
            "sucesso": sucesso,
            "csrf_token": app.state.csrf_token,
            "matrizes": matrizes.listar(), "matriz_form": dados.get("matriz", {}),
            "dbx": {**contexto_da_conexao(pasta_dados, cofre_dbx), **dados.get("dbx", {})},
        }
        html = _ambiente_jinja.get_template("configuracao.html").render(**contexto)
        return HTMLResponse(html, status_code=status)

    @app.get("/", response_class=HTMLResponse)
    def inicio(ok: str = "", antes: str = ""):
        if ok == "matriz-atualizada" and antes.isascii() and antes.isdigit() and len(antes) == 8:
            return pagina(sucesso=f"Matriz atualizada. A raiz anterior desse código era {antes}.")
        return pagina(sucesso=MENSAGENS_OK.get(ok))

    @app.post("/configuracao", response_class=HTMLResponse)
    def configurar(
        request: Request,
        ambiente: str = Form(...),
        cnpj_base: str = Form(...),
        client_id: str = Form(...),
        client_secret: str = Form(""),
        csrf_token: str = Form(""),
    ):
        exigir_origem_e_token(request, csrf_token)
        digitado = {"ambiente": ambiente, "cnpj_base": cnpj_base, "client_id": client_id}
        try:
            config = Configuracao(ambiente=ambiente, cnpj_base=cnpj_base.strip())
        except ValidationError as e:
            primeiro = e.errors()[0]
            mensagem = (
                "O CNPJ base deve ter exatamente 8 dígitos."
                if primeiro["loc"] == ("cnpj_base",)
                else "Escolha um ambiente válido."
            )
            return pagina(422, erro=mensagem, **digitado)
        client_id = client_id.strip()
        salvo = cofre.ler()
        if client_secret.strip():
            novas = Credenciais(client_id, client_secret)
        elif salvo is not None and salvo.client_id == client_id:
            novas = salvo
        else:
            return pagina(422, erro="Informe o Secret da credencial.", **digitado)
        if not client_id:
            return pagina(422, erro="Informe o ID da credencial.", **digitado)
        salvar_configuracao(config, pasta_dados)
        cofre.gravar(novas)
        return RedirectResponse("/?ok=salva", status_code=303)  # F5 não reenvia o formulário

    @app.post("/testar-conexao")
    def testar_conexao(request: Request):
        exigir_origem_e_token(request)
        config = carregar_configuracao(pasta_dados)
        credenciais = cofre.ler()
        if config is None or credenciais is None:
            return JSONResponse({"ok": False, "mensagem": "Configure o ambiente, o CNPJ base e a credencial antes de testar."})
        try:
            modo = cliente_para(config, credenciais).testar_conexao()
        except CredenciaisAusentes:
            mensagem = "Informe o ID e o Secret da credencial."
        except CredenciaisRecusadas:
            mensagem = "A Receita recusou o ID e o Secret informados. Confira a credencial e o ambiente."
        except LimiteToken:
            mensagem = "Limite da Receita atingido (2 tokens por hora). Aguarde e tente de novo."
        except ErroApuracao:
            mensagem = "Não foi possível falar com a Receita agora. Verifique a internet e tente de novo."
        else:
            return JSONResponse({"ok": True, "modo": modo})
        return JSONResponse({"ok": False, "mensagem": mensagem})

    registrar_consultas(
        app, pasta_dados, cofre, cliente_para, exigir_origem_e_token,
        relogio or (lambda: datetime.now(timezone.utc)),
    )
    registrar_darf(
        app, pasta_dados, cofre, cliente_para, exigir_origem_e_token,
        relogio or (lambda: datetime.now(timezone.utc)),
    )
    registrar_importar(app, pasta_dados, exigir_origem_e_token)
    registrar_matrizes(app, matrizes, exigir_origem_e_token, pagina)
    registrar_databricks(app, pasta_dados, cofre_dbx, exigir_origem_e_token, pagina, transporte_databricks)
    registrar_conciliacao(app, pasta_dados, exigir_origem_e_token, relogio or (lambda: datetime.now(timezone.utc)))
    registrar_simulador(app, pasta_dados, exigir_origem_e_token)
    return app

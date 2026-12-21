"""Conexão com o Databricks (na Configuração) e importação de entidades (em Importar)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from apuracao_cbs.config.cofre import Cofre, Credenciais
from apuracao_cbs.config.configuracao import carregar_configuracao
from apuracao_cbs.config.matrizes import Matrizes
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.databricks.acesso import AcessoDatabricks
from apuracao_cbs.databricks.cliente import ClienteDatabricks, ErroDatabricks
from apuracao_cbs.databricks.conexao import (
    ID_TOKEN_PESSOAL,
    ConexaoDatabricks,
    Origem,
    apagar_conexao,
    carregar_conexao,
    salvar_conexao,
    usa_token_pessoal,
)
from apuracao_cbs.databricks.entidades import CAMPOS, conferir_matriz, ler_entidades, separar, sugerir_colunas
from apuracao_cbs.importacao.esquemas import DATASETS
from apuracao_cbs.importacao.servico import ImportacaoInvalida, ServicoImportacao
from apuracao_cbs.web.explorador import registrar_explorador

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def contexto_da_conexao(pasta_dados: Path, cofre: Cofre) -> dict:
    """O que a tela de Configuração mostra; nunca inclui o token nem o Secret."""
    conexao, cred = carregar_conexao(pasta_dados), cofre.ler()
    pessoal = cred is None or usa_token_pessoal(cred)
    return {
        "host": conexao.host if conexao else "", "warehouse_id": conexao.warehouse_id if conexao else "",
        "modo": "token" if pessoal else "servico", "client_id": "" if pessoal else cred.client_id,
        "salva": conexao is not None and cred is not None,
        "explorador": conexao is not None and conexao.explorador,
    }


def registrar_databricks(
    app: FastAPI, pasta_dados: Path, cofre: Cofre, exigir_csrf: Callable[..., None],
    pagina_configuracao: Callable[..., HTMLResponse], transporte: httpx.BaseTransport | None = None,
) -> None:
    servico = ServicoImportacao(Banco(pasta_dados / "dados.db"))

    clientes: dict[tuple, ClienteDatabricks] = {}
    trava = threading.Lock()

    def cliente() -> ClienteDatabricks | None:
        conexao, cred = carregar_conexao(pasta_dados), cofre.ler()
        if not (conexao and cred):
            clientes.clear()
            return None
        # Um cliente (e seu token) por conexão: verificar mil tabelas não pede mil tokens.
        chave = (conexao.host, conexao.warehouse_id, cred.client_id, cred.client_secret)
        with trava:
            if chave not in clientes:
                clientes.clear()
                clientes[chave] = ClienteDatabricks(conexao, cred, transporte)
            return clientes[chave]

    acesso = AcessoDatabricks(Banco(pasta_dados / "dados.db"))
    registrar_explorador(app, pasta_dados, exigir_csrf, cliente, acesso)

    # ---------------- conexão ----------------
    @app.post("/databricks/conexao", response_class=HTMLResponse)
    def salvar(
        request: Request, host: str = Form(""), warehouse_id: str = Form(""), modo: str = Form("token"),
        client_id: str = Form(""), segredo: str = Form(""), csrf_token: str = Form(""),
    ):
        exigir_csrf(request, csrf_token)
        client_id, segredo = client_id.strip(), segredo.strip()
        digitado = {"host": host, "warehouse_id": warehouse_id, "modo": modo, "client_id": client_id}
        anterior, salvo = carregar_conexao(pasta_dados), cofre.ler()
        try:
            conexao = ConexaoDatabricks(host=host, warehouse_id=warehouse_id)
        except ValidationError as e:
            return pagina_configuracao(422, erro=str(e.errors()[0]["ctx"]["error"]), dbx=digitado)
        if modo not in ("token", "servico"):
            return pagina_configuracao(422, erro="Escolha como entrar no Databricks.", dbx=digitado)
        if modo == "servico" and (not client_id or client_id == ID_TOKEN_PESSOAL):
            return pagina_configuracao(422, erro="Informe o ID do Databricks (client_id).", dbx=digitado)
        if segredo and not all(33 <= ord(ch) <= 126 for ch in segredo + client_id):
            return pagina_configuracao(422, dbx=digitado, erro=(
                "O token ou o ID tem espaço ou caractere invisível. Copie de novo, direto da tela do Databricks."))
        identificacao = ID_TOKEN_PESSOAL if modo == "token" else client_id
        if not segredo:
            # Em branco só mantém o que já valia para o mesmo endereço: o segredo salvo não vai para outro.
            if not (salvo and anterior and anterior.host == conexao.host and salvo.client_id == identificacao):
                return pagina_configuracao(
                    422, erro="Informe o token do Databricks." if modo == "token" else "Informe o Secret do Databricks.",
                    dbx=digitado)
            segredo = salvo.client_secret
        if anterior and anterior.host == conexao.host:
            conexao.origem = anterior.origem
        conexao.explorador = anterior is not None and anterior.explorador
        cofre.gravar(Credenciais(identificacao, segredo))
        acesso.limpar()  # outra credencial pode ler outras tabelas
        salvar_conexao(conexao, pasta_dados)
        return RedirectResponse("/?ok=databricks", status_code=303)

    @app.post("/databricks/testar")
    def testar(request: Request):
        exigir_csrf(request)
        c = cliente()
        if c is None:
            return JSONResponse({"ok": False, "mensagem": "Salve a conexão com o Databricks antes de testar."})
        try:
            c.testar()
        except ErroDatabricks as erro:
            return JSONResponse({"ok": False, "mensagem": str(erro)})
        return JSONResponse({"ok": True, "mensagem": "Conexão confirmada: o Databricks respondeu."})

    @app.post("/databricks/remover")
    def remover(request: Request, csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        cofre.apagar()
        acesso.limpar()
        apagar_conexao(pasta_dados)
        return RedirectResponse("/?ok=databricks-removida", status_code=303)

    # ---------------- importação de entidades ----------------
    matrizes = Matrizes(Banco(pasta_dados / "dados.db"))

    def escolher_matriz(codigo: str):
        """(lista, escolhida, raiz): a matriz pedida; senão a da raiz configurada; senão a primeira.
        Sem matrizes cadastradas, vale o CNPJ base da Configuração."""
        lista = matrizes.listar()
        config = carregar_configuracao(pasta_dados)
        escolhida = (next((m for m in lista if m.cod_entidade == codigo), None)
                     or next((m for m in lista if config and m.raiz == config.cnpj_base), None)
                     or (lista[0] if lista else None))
        return lista, escolhida, (escolhida.raiz if escolhida else (config.cnpj_base if config else None))

    def pagina(status: int = 200, **extra) -> HTMLResponse:
        lista, escolhida, raiz = escolher_matriz(extra.pop("matriz", ""))
        contexto = {
            "raiz": raiz, "matrizes": lista, "matriz": escolhida.cod_entidade if escolhida else "",
            "conectado": cliente() is not None, "csrf_token": app.state.csrf_token, "campos": CAMPOS,
            "catalogo": "", "tabela": "", "catalogos": [], "tabelas": [], "colunas": [], "escolha": {}, "salvo": False,
            "previa": None, "assinatura": "", "aviso_matriz": None, "erro": None, "sucesso": None, "atualizar": False,
            **extra}
        return HTMLResponse(_jinja.get_template("databricks.html").render(**contexto), status_code=status)

    @app.get("/importar/databricks", response_class=HTMLResponse)
    def escolher(listar: str = "", catalogo: str = "", tabela: str = "", matriz: str = "",
                 novas: str = "", atualizadas: str = ""):
        """Um passo por vez, e só consulta o Databricks quando o usuário pede."""
        catalogo, tabela = catalogo.strip(), tabela.strip()
        c = cliente()
        dados: dict = {"catalogo": catalogo, "tabela": tabela, "matriz": matriz}
        if all(n.isascii() and n.isdigit() for n in (novas, atualizadas)):  # veio de uma importação de outra matriz
            _, escolhida, raiz = escolher_matriz(matriz)
            config = carregar_configuracao(pasta_dados)
            dados["sucesso"] = (f"Do Databricks, para {escolhida.acronimo if escolhida else raiz}: {int(novas)} incluído(s) e "
                                f"{int(atualizadas)} atualizado(s)." + (
                                    f" Para ver e usar esse cadastro, escolha a raiz {raiz} no CNPJ base da Configuração."
                                    if config is None or config.cnpj_base != raiz else ""))
        if c is None:
            return pagina(**dados)
        if not (listar or catalogo):
            conexao = carregar_conexao(pasta_dados)
            if conexao and conexao.origem:  # tabela padrão: a última usada, com as colunas guardadas, sem consultar
                dados.update(catalogo=conexao.origem.catalogo, tabela=conexao.origem.tabela,
                             escolha=conexao.origem.colunas, salvo=True)
            return pagina(**dados)
        try:
            if not catalogo:
                dados["catalogos"] = c.catalogos()
            elif not tabela:
                dados["tabelas"] = c.tabelas(catalogo)
                if not dados["tabelas"]:
                    dados["erro"] = "Não encontrei tabelas nesse catálogo. Confira o nome e o seu acesso."
            else:
                esquema, _, nome = tabela.partition(".")
                dados["colunas"] = c.colunas(catalogo, esquema, nome)
                if not dados["colunas"]:
                    dados["erro"] = "Não encontrei essa tabela. Use o formato esquema.tabela e confira o seu acesso."
                conexao = carregar_conexao(pasta_dados)
                origem = conexao.origem if conexao else None
                usada = origem is not None and (origem.catalogo, origem.tabela) == (catalogo, tabela)
                dados["escolha"] = {**sugerir_colunas(dados["colunas"]), **(origem.colunas if usada else {})}
        except ErroDatabricks as erro:
            return pagina(502, **{**dados, "erro": str(erro)})
        return pagina(**dados)

    @app.post("/importar/databricks", response_class=HTMLResponse)
    async def importar(request: Request):
        form = await request.form()
        campos = {k: v for k, v in form.items() if isinstance(v, str)}
        exigir_csrf(request, campos.get("csrf_token", ""))
        return await run_in_threadpool(_importar, campos)

    def _importar(form: dict[str, str]):
        c = cliente()
        pedido = form.get("matriz", "").strip()
        lista, escolhida, raiz = escolher_matriz(pedido)
        catalogo, tabela = form.get("catalogo", "").strip(), form.get("tabela", "").strip()
        escolha = {campo.nome: form.get(f"col_{campo.nome}", "") for campo in CAMPOS}
        atualizar, salvo = form.get("atualizar") == "sim", form.get("salvo") == "1"
        cod = escolhida.cod_entidade if escolhida else ""
        assinatura = json.dumps([catalogo, tabela, escolha, atualizar, cod, raiz], ensure_ascii=False)
        dados: dict = {"catalogo": catalogo, "tabela": tabela, "escolha": escolha, "atualizar": atualizar,
                       "assinatura": assinatura, "salvo": salvo, "matriz": pedido}
        if c is None or raiz is None:
            return pagina(422, erro="Cadastre a matriz (ou informe o CNPJ base) e a conexão com o Databricks antes de importar.", **dados)
        if lista and pedido != cod:  # nunca importa numa matriz que o usuário não escolheu
            return pagina(422, erro=(f"A matriz {pedido} não está mais cadastrada. Escolha outra." if pedido
                                     else "Escolha a matriz que será importada."), **dados)
        try:
            if not salvo:
                esquema, _, nome = tabela.partition(".")
                dados["colunas"] = c.colunas(catalogo, esquema, nome)
            leitura = ler_entidades(c, catalogo, tabela, escolha, raiz)
            dados["aviso_matriz"] = conferir_matriz(c, catalogo, tabela, escolha, cod, raiz) if escolhida else None
        except ErroDatabricks as erro:
            return pagina(502, erro=str(erro), **dados)
        novas, mudadas = separar(leitura.entidades, servico.ler("estabelecimentos", raiz), atualizar)
        dados["previa"] = {"leitura": leitura, "novas": novas, "mudadas": mudadas}
        if not leitura.entidades:
            return pagina(422, erro=f"Nenhum CNPJ válido da raiz {raiz} nessa tabela. Confira a coluna do CNPJ.", **dados)
        if form.get("acao") != "importar":
            return pagina(**dados)
        if form.get("conferido") != assinatura:  # mudou algo depois de conferir: mostra antes de gravar
            return pagina(409, erro="A escolha mudou depois da conferência. Confira a lista abaixo e clique em Importar.", **dados)
        if novas or mudadas:
            linhas = [{k: e[k] or "" for k in DATASETS["estabelecimentos"].nomes} for e in novas + mudadas]
            try:
                servico.importar("estabelecimentos", list(linhas[0]), linhas, f"Databricks: {catalogo}.{tabela}", raiz)
            except ImportacaoInvalida as erro:
                return pagina(422, erro=f"{erro} {erro.erros[0].mensagem}", **dados)
            except (sqlite3.Error, OSError, RuntimeError):
                return pagina(503, erro="Não foi possível gravar agora; nada foi alterado. Tente de novo em instantes.", **dados)
        conexao = carregar_conexao(pasta_dados)
        if conexao:
            salvar_conexao(conexao.model_copy(update={
                "origem": Origem(catalogo=catalogo, tabela=tabela, colunas=escolha)}), pasta_dados)
        config = carregar_configuracao(pasta_dados)
        contagem = f"novas={len(novas)}&atualizadas={len(mudadas)}"
        if config is not None and config.cnpj_base == raiz:
            return RedirectResponse(f"/estabelecimentos?{contagem}", status_code=303)
        return RedirectResponse(f"/importar/databricks?matriz={cod}&{contagem}", status_code=303)

"""Tela do explorador do Databricks. Fica escondida até o usuário ligar na Configuração deste computador."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.databricks import explorador as exp
from apuracao_cbs.databricks.acesso import NEGADA, AcessoDatabricks, negativa, situacao_de
from apuracao_cbs.databricks.cliente import ClienteDatabricks, ErroDatabricks
from apuracao_cbs.databricks.conexao import carregar_conexao, salvar_conexao

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def _milhar(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _valor(v: str | None, tipo: str) -> str:
    """Número com casas decimais no formato brasileiro. Inteiro fica como veio: pode ser código, não quantidade."""
    if v is None:
        return ""
    if tipo.lower().startswith(("decimal", "double", "float")):
        try:
            n = Decimal(v)
        except InvalidOperation:
            return v
        if n.is_finite() and (n != n.to_integral_value() or "." in v):
            return f"{n:,f}".translate(str.maketrans(",.", ".,"))
    return v


_jinja.filters["milhar"] = _milhar
_jinja.filters["valor"] = _valor
_jinja.globals["NUMERICOS"] = {"BYTE", "SHORT", "INT", "LONG", "FLOAT", "DOUBLE", "DECIMAL"}


def registrar_explorador(app: FastAPI, pasta_dados: Path, exigir_csrf: Callable[..., None],
                         cliente: Callable[[], ClienteDatabricks | None], acesso: AcessoDatabricks) -> None:
    def ligado() -> bool:
        conexao = carregar_conexao(pasta_dados)
        return conexao is not None and conexao.explorador

    def pagina(status: int = 200, **extra) -> HTMLResponse:
        contexto = {"csrf_token": app.state.csrf_token, "erro": None, "catalogos": None, "itens": None, "colunas": None,
                    "linhas": None, "catalogo": "", "esquema": "", "tabela": "", "termo": "", "em": "tabela",
                    "situacao": {}, "contagens": {}, "testes": {}, "vazias": False, "verificadas": 0, "sql": None, "modelos": [], "resultado": None,
                    "max_resultado": exp.MAX_RESULTADO, "coluna_filtro": "", "texto": "", "max_lista": exp.MAX_LISTA, "max_amostra": exp.MAX_AMOSTRA, **extra}
        return HTMLResponse(_jinja.get_template("explorador.html").render(**contexto), status_code=status)

    @app.post("/databricks/explorador")
    def ligar(request: Request, ligar: str = Form(""), csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        conexao = carregar_conexao(pasta_dados)
        if conexao is None:
            return RedirectResponse("/", status_code=303)
        conexao.explorador = ligar == "sim"
        salvar_conexao(conexao, pasta_dados)
        return RedirectResponse("/explorador" if conexao.explorador else "/", status_code=303)

    @app.get("/explorador", response_class=HTMLResponse)
    def ver(listar: str = "", catalogo: str = "", esquema: str = "", tabela: str = "", termo: str = "", em: str = "tabela",
            vazias: str = ""):
        c = cliente()
        if not ligado() or c is None:
            return RedirectResponse("/", status_code=303)
        termo = termo.strip()[:100]
        dados: dict = {"catalogo": catalogo, "esquema": esquema, "tabela": tabela, "termo": termo, "em": em}
        try:
            if catalogo and esquema and tabela:
                dados["colunas"] = exp.descrever(c, catalogo, esquema, tabela)
                if not dados["colunas"]:
                    return pagina(404, erro="Não encontrei essa tabela, ou a credencial não a enxerga.", **dados)
                dados["modelos"] = exp.modelos(catalogo, esquema, tabela, dados["colunas"])
                dados["sql"] = dados["modelos"][0][1]
                dados["contagens"] = acesso.contagens()
            elif catalogo:
                dados["itens"] = exp.listar(c, catalogo)
            elif termo:
                dados["itens"] = exp.buscar(c, termo, em)
            elif vazias:  # só o que já foi verificado e está guardado: não consulta o Databricks
                guardado = acesso.ler()
                dados["vazias"] = True
                dados["verificadas"] = sum(1 for k in guardado if k[2])
                dados["itens"] = [exp.ItemTabela(*k, "", "") for k in sorted(guardado) if situacao_de(guardado, *k) == "vazia"]
            elif listar:
                dados["catalogos"] = exp.resumo_catalogos(c)
                guardado = acesso.ler()
                dados["situacao"] = {nome: situacao_de(guardado, nome) for nome, _ in dados["catalogos"]}
                # quem já teve uma tabela lida não precisa ser testado de novo
                dados["situacao"].update({k[0]: "tem" for k, s in guardado.items() if s != NEGADA})
            if dados.get("itens"):
                guardado = acesso.ler()
                dados["situacao"] = {(t.catalogo, t.esquema, t.nome): situacao_de(guardado, t.catalogo, t.esquema, t.nome)
                                     for t in dados["itens"]}
                dados["contagens"], dados["testes"] = acesso.contagens(), acesso.testes()
        except ErroDatabricks as erro:
            return pagina(502, erro=str(erro), **dados)
        return pagina(**dados)

    @app.post("/explorador/amostra", response_class=HTMLResponse)
    def ver_amostra(
        request: Request, catalogo: str = Form(""), esquema: str = Form(""), tabela: str = Form(""),
        coluna_filtro: str = Form(""), texto: str = Form(""), csrf_token: str = Form(""),
    ):
        """POST para o texto procurado (pode ser um CNPJ) não ficar no endereço nem no histórico."""
        exigir_csrf(request, csrf_token)
        c = cliente()
        if not ligado() or c is None:
            return RedirectResponse("/", status_code=303)
        texto = texto.strip()[:200]
        dados: dict = {"catalogo": catalogo, "esquema": esquema, "tabela": tabela, "coluna_filtro": coluna_filtro, "texto": texto}
        try:
            dados["colunas"] = exp.descrever(c, catalogo, esquema, tabela)
            dados["modelos"] = exp.modelos(catalogo, esquema, tabela, dados["colunas"])
            dados["sql"], dados["contagens"] = dados["modelos"][0][1], acesso.contagens()
            dados["linhas"] = exp.amostra(c, catalogo, esquema, tabela, [x.nome for x in dados["colunas"]], coluna_filtro, texto)
        except ErroDatabricks as erro:
            return pagina(502, erro=str(erro), **dados)
        return pagina(**dados)

    @app.get("/explorador/consulta", response_class=HTMLResponse)
    def ver_consulta():
        if not ligado() or cliente() is None:
            return RedirectResponse("/", status_code=303)
        return pagina(sql="")

    @app.post("/explorador/consulta", response_class=HTMLResponse)
    def rodar_consulta(
        request: Request, sql: str = Form(""), catalogo: str = Form(""), esquema: str = Form(""), tabela: str = Form(""),
        csrf_token: str = Form(""),
    ):
        """POST para o SQL não ficar no endereço nem no histórico. Nem ele nem o resultado são gravados."""
        exigir_csrf(request, csrf_token)
        c = cliente()
        if not ligado() or c is None:
            return RedirectResponse("/", status_code=303)
        dados: dict = {"catalogo": catalogo, "esquema": esquema, "tabela": tabela, "sql": sql}
        try:
            exp.so_leitura(sql)  # recusa antes de qualquer ida ao Databricks
            if catalogo and esquema and tabela:  # veio da página da tabela: volta para ela
                dados["colunas"] = exp.descrever(c, catalogo, esquema, tabela)
                dados["modelos"] = exp.modelos(catalogo, esquema, tabela, dados["colunas"])
                dados["contagens"] = acesso.contagens()
            dados["resultado"] = exp.consultar(c, sql)
        except ErroDatabricks as erro:
            return pagina(502, erro=str(erro), **dados)
        return pagina(**dados)

    @app.post("/explorador/verificar")
    def verificar(request: Request, catalogo: str = Form(""), esquema: str = Form(""), tabela: str = Form(""),
                  contar: str = Form("")):
        exigir_csrf(request)
        c = cliente()
        if not ligado() or c is None:
            return JSONResponse({"situacao": "erro", "mensagem": "Explorador desligado."}, status_code=403)
        try:
            if not tabela:  # só o catálogo: testa a primeira tabela e descobre se o catálogo inteiro é negado
                primeira = exp.primeira_tabela(c, catalogo)
                if primeira is None:
                    return JSONResponse({"situacao": "vazia", "mensagem": "sem tabelas visíveis"})
                esquema, tabela = primeira
            tem = exp.tem_dados(c, catalogo, esquema, tabela)
            testada_em = acesso.gravar(catalogo, esquema, tabela, "tem" if tem else "vazia")
            resposta = {"situacao": "tem" if tem else "vazia", "mensagem": "tem dados" if tem else "vazia",
                        "testada_em": testada_em}
            if contar:
                # contar pode ser pesado (view): se não der, a tabela continua marcada como “tem dados”
                try:
                    n = exp.contar(c, catalogo, esquema, tabela) if tem else 0
                except ErroDatabricks:
                    n = None
                resposta.update(linhas=n, contada_em=acesso.gravar_contagem(catalogo, esquema, tabela, n).contada_em)
            return JSONResponse(resposta)
        except ErroDatabricks as erro:
            texto = str(erro)
            alcance = negativa(texto, catalogo, esquema)
            if alcance is None:
                return JSONResponse({"situacao": "erro", "mensagem": texto[:200]})
            acesso.gravar(catalogo, esquema, tabela, NEGADA, alcance)
            return JSONResponse({"situacao": NEGADA, "alcance": alcance, "mensagem": "sem permissão de leitura"})

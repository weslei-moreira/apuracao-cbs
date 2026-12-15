"""Tela de importação da contabilidade: modelos, exemplos, envio de CSV/xlsx e histórico."""

from __future__ import annotations

import unicodedata
import sqlite3
from collections.abc import Callable
from urllib.parse import urlparse
from pathlib import Path, PurePath

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.config.configuracao import carregar_configuracao
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import BRASILIA
from apuracao_cbs.importacao.esquemas import DATASETS
from apuracao_cbs.importacao.leitores import ErroLeitura, ler_csv, ler_xlsx
from apuracao_cbs.importacao.modelos import gerar_csv, gerar_xlsx
from apuracao_cbs.importacao.servico import (
    ConflitoImportacao,
    ImportacaoInvalida,
    ServicoImportacao,
)

MAX_BYTES = 10 * 1024 * 1024
MARGEM_CORPO = 1024 * 1024  # envelope multipart além do arquivo
MAX_ERROS_NA_TELA = 200

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def _nome_base(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return sem_acento.strip().lower().replace(" ", "_").replace("-", "_")


def _mensagem_de_sucesso(inseridas: int, substituidas: int) -> str:
    mensagem = f"Importadas {inseridas} linha(s)."
    if substituidas:
        mensagem += f" Substituídas {substituidas} linha(s) anteriores."
    return mensagem


def registrar_importar(app: FastAPI, pasta_dados: Path, exigir_csrf: Callable[..., None]) -> None:
    servico = ServicoImportacao(Banco(pasta_dados / "dados.db"))

    @app.middleware("http")
    async def barrar_antes_de_ler_o_corpo(request: Request, call_next):
        """Confere origem e tamanho ANTES de o servidor receber o arquivo inteiro."""
        if request.method == "POST" and request.url.path == "/importar":
            origem = request.headers.get("origin")
            if (origem and urlparse(origem).hostname not in ("127.0.0.1", "localhost")) or (
                request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none")
            ):
                return PlainTextResponse("Origem não permitida.", status_code=403)
            tamanho = request.headers.get("content-length", "")
            if tamanho.isdigit() and int(tamanho) > MAX_BYTES + MARGEM_CORPO:
                return PlainTextResponse("Arquivo grande demais.", status_code=413)
        return await call_next(request)

    def raiz() -> str | None:
        config = carregar_configuracao(pasta_dados)
        return config.cnpj_base if config else None

    def pagina(status: int = 200, **extra) -> HTMLResponse:
        r = raiz()
        contexto: dict = {"configurado": r is not None, "csrf_token": app.state.csrf_token,
                          "datasets": DATASETS, "erros": [], "sucesso": None, "erro": None, "conflito": None,
                          "avisos": [], **extra}
        if r is not None:
            contexto["contagens"] = servico.contagens(r)
            contexto["historico"] = [
                {"arquivo": h.arquivo, "tabela": DATASETS[h.dataset].rotulo,
                 "quando": h.importada_em.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M"),
                 "linhas": h.linhas, "substituiu": h.substituiu}
                for h in servico.historico(r)
            ]
        return HTMLResponse(_jinja.get_template("importar.html").render(**contexto), status_code=status)

    @app.get("/importar", response_class=HTMLResponse)
    def ver(importadas: str = "", substituidas: str = ""):
        if importadas.isascii() and importadas.isdigit() and (not substituidas or (substituidas.isascii() and substituidas.isdigit())):
            return pagina(sucesso=_mensagem_de_sucesso(int(importadas), int(substituidas or 0)))
        return pagina()

    @app.get("/importar/{tipo}/{arquivo}")
    def baixar(tipo: str, arquivo: str):
        if tipo not in ("modelo", "exemplo"):
            raise HTTPException(404)
        exemplo = tipo == "exemplo"
        if arquivo == "contabilidade.xlsx":
            corpo = gerar_xlsx(exemplo)
            midia = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif arquivo.endswith(".csv") and arquivo[:-4] in DATASETS:
            corpo = gerar_csv(arquivo[:-4], exemplo)
            midia = "text/csv; charset=utf-8"
        else:
            raise HTTPException(404)
        return Response(corpo, media_type=midia, headers={"Content-Disposition": f'attachment; filename="{tipo}_{arquivo}"'})

    @app.post("/importar", response_class=HTMLResponse)
    def enviar(
        request: Request,
        arquivo: UploadFile,
        tabela: str = Form("auto"),
        acao: str = Form("importar"),
        substituir: str = Form(""),
        csrf_token: str = Form(""),
    ):
        exigir_csrf(request, csrf_token)
        r = raiz()
        if r is None:
            return pagina(422, erro="Configure a conexão (CNPJ base) na página de Configuração antes de importar.")
        conteudo = arquivo.file.read(MAX_BYTES + 1)
        if len(conteudo) > MAX_BYTES:
            return pagina(413, erro=f"O arquivo passa de {MAX_BYTES // (1024 * 1024)} MB. Divida-o por período.")
        nome = PurePath((arquivo.filename or "arquivo").replace("\\", "/")).name[:100]
        sufixo = PurePath(nome).suffix.lower()
        try:
            if sufixo == ".xlsx":
                pacotes = ler_xlsx(conteudo)
            elif sufixo == ".csv":
                escolhida = _nome_base(PurePath(nome).stem) if tabela == "auto" else tabela
                if escolhida not in DATASETS:
                    return pagina(422, erro="Não reconheci a tabela pelo nome do arquivo. Escolha a tabela no formulário.")
                pacotes = {escolhida: ler_csv(conteudo)}
            else:
                return pagina(422, erro="Envie um arquivo .csv ou .xlsx.")
        except ErroLeitura as erro:
            return pagina(422, erro=str(erro))

        erros, conflitos, previas = [], {}, {}
        for dataset, (cabecalho, linhas) in pacotes.items():
            p = servico.previa(dataset, cabecalho, linhas, r)
            previas[dataset] = p
            erros += [{"tabela": DATASETS[dataset].rotulo, "linha": e.linha, "coluna": e.coluna or "", "mensagem": e.mensagem}
                      for e in p.erros]
            if p.competencias_existentes:
                conflitos[DATASETS[dataset].rotulo] = p.competencias_existentes
        if erros:
            extra = max(0, len(erros) - MAX_ERROS_NA_TELA)
            return pagina(422, erros=erros[:MAX_ERROS_NA_TELA], erro=(
                f"Encontrei {len(erros)} erro(s). Nada foi gravado. Corrija o arquivo e envie de novo."
                + (f" Mostrando os primeiros {MAX_ERROS_NA_TELA}." if extra else "")))
        avisos: list[str] = []
        total = sum(p.validas for p in previas.values())
        if acao == "validar":
            return pagina(sucesso=f"Arquivo válido: {total} linha(s). Nada foi gravado.", conflito=conflitos or None, avisos=avisos)
        if conflitos and substituir != "sim":
            return pagina(409, conflito=conflitos, avisos=avisos, erro=(
                "Já há dados importados para os períodos abaixo. Marque “Substituir” e envie de novo para trocá-los."))
        try:
            resultado = servico.importar_lote(pacotes, nome, r, substituir=substituir == "sim")
        except (ImportacaoInvalida, ConflitoImportacao) as erro:  # corrida com outro envio
            return pagina(409, erro=str(erro))
        except (sqlite3.Error, OSError, RuntimeError):
            return pagina(503, erro="Não foi possível gravar agora; nada foi alterado. Tente de novo em instantes.")
        inseridas, substituidas = resultado.inseridas, resultado.substituidas
        # Redireciona: recarregar a página não reenvia o arquivo.
        return RedirectResponse(f"/importar?importadas={inseridas}&substituidas={substituidas}", status_code=303)

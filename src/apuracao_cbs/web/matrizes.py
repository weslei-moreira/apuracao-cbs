"""Cadastro de matrizes, na tela de Configuração."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from apuracao_cbs.config.matrizes import MatrizInvalida, Matrizes, validar


def registrar_matrizes(app: FastAPI, matrizes: Matrizes, exigir_csrf: Callable[..., None],
                       pagina_configuracao: Callable[..., HTMLResponse]) -> None:
    @app.post("/matrizes", response_class=HTMLResponse)
    def salvar(request: Request, cod_entidade: str = Form(""), raiz: str = Form(""),
               acronimo: str = Form(""), csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        try:
            anterior = matrizes.salvar(validar(cod_entidade, raiz, acronimo))
        except MatrizInvalida as erro:
            return pagina_configuracao(422, erro=str(erro), matriz={"cod_entidade": cod_entidade, "raiz": raiz, "acronimo": acronimo})
        if anterior is not None and anterior.raiz != validar(cod_entidade, raiz, acronimo).raiz:  # trocou a raiz de um código existente
            return RedirectResponse(f"/?ok=matriz-atualizada&antes={anterior.raiz}#matrizes", status_code=303)
        return RedirectResponse("/?ok=matriz#matrizes", status_code=303)

    @app.post("/matrizes/remover", response_class=HTMLResponse)
    def remover(request: Request, cod_entidade: str = Form(""), csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        achou = matrizes.remover(cod_entidade.strip())
        return RedirectResponse(f"/?ok={'matriz-removida' if achou else 'matriz-inexistente'}#matrizes", status_code=303)

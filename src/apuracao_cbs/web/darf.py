"""Tela de DARF: gerar PCONT (contribuinte) e RAD (adquirente) e ver o resultado."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date, datetime
from urllib.parse import urlparse
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.config.cofre import Cofre, Credenciais
from apuracao_cbs.config.configuracao import Configuracao, carregar_configuracao
from apuracao_cbs.darf.modelos import MENSAGENS, Opcao, PedidoPcont, PedidoRad, traduzir_erro
from apuracao_cbs.dados.arquivos import ArmazemArquivos
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.dados.solicitacoes import BRASILIA, RepositorioSolicitacoes
from apuracao_cbs.jobs.servico import ServicoConsultas
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.erros import (
    CotaExcedida,
    CredenciaisAusentes,
    CredenciaisRecusadas,
    ErroApuracao,
    LimiteToken,
    PedidoDuplicado,
    RecusaDefinitiva,
)
from apuracao_cbs.web.consultas import _mensagem

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def brl(valor: Decimal | None) -> str:
    if valor is None:
        return ""
    texto = f"{valor:,.2f}"
    return texto.replace(",", "#").replace(".", ",").replace("#", ".")


def data_br(texto: str | None) -> str:
    try:
        return date.fromisoformat(texto).strftime("%d/%m/%Y") if texto else ""
    except ValueError:
        return texto or ""


_jinja.filters["brl"] = brl
_jinja.filters["data_br"] = data_br


def _numero(texto: str) -> str:
    """'1.500,75' ou 'R$ 1500.75' viram '1500.75'; o modelo valida o resto."""
    limpo = texto.replace("R$", "").strip().replace(" ", "")
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    return limpo


def _opcao(texto: str) -> Opcao:
    try:
        return {"total": Opcao.TOTAL, "parcial": Opcao.PARCIAL}[texto]
    except KeyError:
        raise ValueError("Escolha uma opção de pagamento válida (total ou parcial).") from None


def registrar_darf(
    app: FastAPI,
    pasta_dados: Path,
    cofre: Cofre,
    cliente_para: Callable[[Configuracao, Credenciais], ClienteReceita],
    exigir_csrf: Callable[..., None],
    relogio: Callable[[], datetime],
) -> None:
    repo = RepositorioSolicitacoes(Banco(pasta_dados / "dados.db"))
    armazem = ArmazemArquivos(pasta_dados)

    def servico() -> ServicoConsultas | None:
        config = carregar_configuracao(pasta_dados)
        credenciais = cofre.ler()
        if config is None or credenciais is None:
            return None
        return ServicoConsultas(config, cliente_para(config, credenciais), repo, armazem, relogio)

    def pagina(
        status: int = 200, erro: str | None = None, sucesso: str | None = None, form: dict | None = None
    ) -> HTMLResponse:
        svc = servico()
        contexto: dict = {
            "erro": erro, "sucesso": sucesso, "csrf_token": app.state.csrf_token, "configurado": svc is not None,
            "form": form or {},
        }
        if svc is not None:
            contexto["solicitacoes"] = [
                {
                    "id": s.id,
                    "tipo": "PCONT" if s.api == "pcont" else "RAD",
                    "aberta_em": s.aberta_em.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M"),
                    "tiquete": s.tiquete,
                    "situacao": s.situacao,
                    "detalhe": s.mensagem_erro or s.avisos or "",
                }
                for s in svc.recentes(200) if s.api in ("pcont", "rad")
            ]
        return HTMLResponse(_jinja.get_template("darf.html").render(**contexto), status_code=status)

    def abrir(request: Request, csrf_token: str, confirmar: str, montar, form: dict) -> HTMLResponse | RedirectResponse:
        exigir_csrf(request, csrf_token)
        svc = servico()
        if svc is None:
            return pagina(422, erro="Configure a conexão antes de gerar o DARF.", form=form)
        if confirmar != "sim":
            return pagina(422, erro="Confirme que deseja pedir este DARF à Receita.", form=form)
        try:
            pedido = montar()
        except ValueError as erro:
            return pagina(422, erro=str(erro), form=form)
        try:
            solicitacao = svc.abrir_darf(pedido)
        except PedidoDuplicado as erro:
            return pagina(409, erro=str(erro), form=form)
        except RecusaDefinitiva as erro:
            texto = MENSAGENS.get(erro.codigo or "") or str(erro)
            return pagina(422, erro=f"A Receita recusou o pedido: {texto}", form=form)
        except (CotaExcedida, LimiteToken) as erro:
            return pagina(429, erro=_mensagem(erro), form=form)
        except (CredenciaisAusentes, CredenciaisRecusadas) as erro:
            return pagina(502, erro=_mensagem(erro), form=form)
        except ErroApuracao:
            # Resultado incerto: redireciona para o F5 não reenviar o pedido.
            return RedirectResponse("/darf?erro=rede", status_code=303)
        return RedirectResponse(f"/darf?aberta={solicitacao.id}", status_code=303)

    @app.get("/darf", response_class=HTMLResponse)
    def ver_darf(aberta: str = "", erro: str = ""):
        if erro == "rede":
            return pagina(erro=(
                "Não foi possível confirmar se a Receita recebeu o pedido. Ele ficou como INCERTA: "
                "confira no portal antes de tentar de novo."
            ))
        svc = servico()
        if aberta.isdigit() and svc is not None:
            s = svc.obter(int(aberta))
            if s is not None and s.api in ("pcont", "rad"):
                return pagina(sucesso=f"DARF solicitado. Tíquete {s.tiquete}. A Receita pode levar alguns minutos.")
        return pagina()

    @app.post("/darf/pcont", response_class=HTMLResponse)
    def gerar_pcont(
        request: Request,
        pa: str = Form(""),
        opcao: str = Form(""),
        valor: str = Form(""),
        confirmar: str = Form(""),
        csrf_token: str = Form(""),
    ):
        def montar() -> PedidoPcont:
            escolha = _opcao(opcao)
            return PedidoPcont(pa=pa.strip(), opcao=escolha, valor_parcial=_numero(valor) or None)  # type: ignore[arg-type]

        return abrir(request, csrf_token, confirmar, montar, {"pcont": {"pa": pa, "opcao": opcao, "valor": valor}})

    @app.post("/darf/rad", response_class=HTMLResponse)
    def gerar_rad(
        request: Request,
        chaves: str = Form(""),
        opcao: str = Form(""),
        valores: str = Form(""),
        confirmar: str = Form(""),
        csrf_token: str = Form(""),
    ):
        def montar() -> PedidoRad:
            escolha = _opcao(opcao)
            lista = tuple(c for c in re.split(r"[\s,;]+", chaves) if c)
            linhas = tuple(_numero(v) for v in re.split(r"[\r\n;]+", valores) if v.strip())
            return PedidoRad(chaves=lista, opcao=escolha, valores_parciais=linhas or None)  # type: ignore[arg-type]

        return abrir(request, csrf_token, confirmar, montar, {"rad": {"chaves": chaves, "opcao": opcao, "valores": valores}})

    def host_da_receita(link: str | None) -> str | None:
        """Só vira link o PDF servido por um endereço https do governo (gov.br)."""
        if not link:
            return None
        partes = urlparse(link)
        host = partes.hostname or ""
        return link if partes.scheme == "https" and host.endswith(".gov.br") else None

    def detalhe_html(svc: ServicoConsultas, id: int, status: int = 200, erro: str | None = None) -> HTMLResponse:
        s = svc.obter(id)
        if s is None or s.api not in ("pcont", "rad"):
            raise HTTPException(404, "DARF não encontrado.")
        pedido = {}
        if s.parametros:
            try:
                pedido = json.loads(s.parametros)
            except ValueError:
                pedido = {}
        try:
            if pedido.get("valor"):
                pedido["valor_fmt"] = brl(Decimal(pedido["valor"]))
            if pedido.get("valores"):
                pedido["valores_fmt"] = [brl(Decimal(v)) for v in pedido["valores"]]
        except ArithmeticError:
            pass
        resultado = svc.resultado_darf(id)
        erro_situacao = traduzir_erro(s.codigo_erro) if s.situacao in ("ERRO", "EXPIRADA") and s.codigo_erro else None
        html = _jinja.get_template("darf_detalhe.html").render(
            s=s,
            tipo="PCONT" if s.api == "pcont" else "RAD",
            aberta_em=s.aberta_em.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M"),
            pedido=pedido,
            r=resultado,
            link_pdf=host_da_receita(resultado.link_pdf if resultado else None),
            erro_situacao=erro_situacao,
            erro_retorno=traduzir_erro(resultado.codigo) if resultado and not resultado.sucesso and resultado.codigo else None,
            csrf_token=app.state.csrf_token,
            erro=erro,
        )
        return HTMLResponse(html, status_code=status)

    @app.get("/darf/{id}", response_class=HTMLResponse)
    def detalhe(id: int):
        svc = servico()
        if svc is None:
            raise HTTPException(404, "DARF não encontrado.")
        return detalhe_html(svc, id)

    @app.post("/darf/{id}/descartar", response_class=HTMLResponse)
    def descartar(request: Request, id: int, confirmar: str = Form(""), csrf_token: str = Form("")):
        exigir_csrf(request, csrf_token)
        svc = servico()
        if svc is None or svc.obter(id) is None:
            raise HTTPException(404, "DARF não encontrado.")
        if confirmar != "sim":
            return detalhe_html(svc, id, 422, "Confirme que conferiu no portal.")
        svc.descartar(id)
        return detalhe_html(svc, id)

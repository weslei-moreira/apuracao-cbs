"""Tela do simulador dos cenários A, A2, B e B2."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apuracao_cbs.config.configuracao import carregar_configuracao
from apuracao_cbs.dados.banco import Banco
from apuracao_cbs.simulador.dados import carregar_entradas, carregar_parametros, ler_parametros, salvar_parametros
from apuracao_cbs.simulador.motor import simular
from apuracao_cbs.simulador.parametros import Parametros
from apuracao_cbs.simulador.relatorio import relatorio_csv, relatorio_xlsx
from apuracao_cbs.web.conciliacao import reais

_jinja = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)
_jinja.filters["reais"] = reais


def pct_saida(fracao: Decimal) -> str:
    """0,088 -> '8,8' (percentual com vírgula, sem zeros à toa)."""
    texto = format((fracao * 100).normalize(), "f")
    return texto.replace(".", ",")


def pct_entrada(texto: str, nome: str) -> Decimal:
    try:
        return Decimal(texto.strip().replace("%", "").replace(",", ".")) / 100
    except InvalidOperation:
        raise ValueError(f"{nome}: informe um percentual, como 8,8.") from None


def campos_do_formulario(p: Parametros) -> dict[str, str]:
    return {
        "aliquota_pct": pct_saida(p.aliquota_cbs), "fator_reduzida_pct": pct_saida(p.fator_aliquota_reduzida),
        "fracao_desconhecido_pct": pct_saida(p.fracao_credito_desconhecido),
        "fracao_simples_pct": pct_saida(p.fracao_credito_simples), "fracao_mei_pct": pct_saida(p.fracao_credito_mei),
        "base_compras_pct": pct_saida(p.base_compras_pct), "modo_preco": p.modo_preco,
        "leitura_livros": p.leitura_livros, "outras_operacoes": p.outras_operacoes,
        "excluir_icms": "sim" if p.excluir_icms_da_base else "", "criterio_rateio": p.criterio_rateio,
        "periodo_inicio": p.periodo_inicio or "", "periodo_fim": p.periodo_fim or "",
    }


def registrar_simulador(app: FastAPI, pasta_dados: Path, exigir_csrf: Callable[..., None]) -> None:
    banco = Banco(pasta_dados / "dados.db")

    def raiz() -> str | None:
        config = carregar_configuracao(pasta_dados)
        return config.cnpj_base if config else None

    def pagina(status: int = 200, erro: str | None = None, sucesso: str | None = None,
               digitado: dict[str, str] | None = None) -> HTMLResponse:
        r = raiz()
        parametros, aviso_arquivo = ler_parametros(pasta_dados)
        contexto: dict = {"configurado": r is not None, "csrf_token": app.state.csrf_token, "erro": erro,
                          "sucesso": sucesso, "aviso_arquivo": aviso_arquivo, "eh_exemplo": parametros.eh_exemplo,
                          "campos": digitado if digitado is not None else campos_do_formulario(parametros)}
        if r is not None:
            sim = simular(carregar_entradas(banco, r), parametros)
            contexto.update(sim=sim, cenarios=list(sim.cenarios.values()),
                            base_a_pagar=sim.cenarios["A"].totais.a_pagar)
        return HTMLResponse(_jinja.get_template("simulador.html").render(**contexto), status_code=status)

    @app.get("/simulador", response_class=HTMLResponse)
    def ver(salvo: str = ""):
        return pagina(sucesso="Parâmetros salvos." if salvo == "1" else None)

    @app.post("/simulador/parametros", response_class=HTMLResponse)
    def salvar(
        request: Request,
        aliquota_pct: str = Form(""), modo_preco: str = Form(""), leitura_livros: str = Form(""),
        outras_operacoes: str = Form(""), excluir_icms: str = Form(""), fator_reduzida_pct: str = Form(""),
        fracao_desconhecido_pct: str = Form(""), fracao_simples_pct: str = Form(""), fracao_mei_pct: str = Form(""),
        base_compras_pct: str = Form(""), criterio_rateio: str = Form(""), periodo_inicio: str = Form(""),
        periodo_fim: str = Form(""), csrf_token: str = Form(""),
    ):
        exigir_csrf(request, csrf_token)
        digitado = {
            "aliquota_pct": aliquota_pct, "modo_preco": modo_preco, "leitura_livros": leitura_livros,
            "outras_operacoes": outras_operacoes, "excluir_icms": excluir_icms, "fator_reduzida_pct": fator_reduzida_pct,
            "fracao_desconhecido_pct": fracao_desconhecido_pct, "fracao_simples_pct": fracao_simples_pct,
            "fracao_mei_pct": fracao_mei_pct, "base_compras_pct": base_compras_pct, "criterio_rateio": criterio_rateio,
            "periodo_inicio": periodo_inicio, "periodo_fim": periodo_fim,
        }
        try:
            parametros = Parametros(
                aliquota_cbs=pct_entrada(aliquota_pct, "aliquota_cbs"), modo_preco=modo_preco,
                leitura_livros=leitura_livros, outras_operacoes=outras_operacoes,
                excluir_icms_da_base=excluir_icms == "sim",
                fator_aliquota_reduzida=pct_entrada(fator_reduzida_pct, "fator_aliquota_reduzida"),
                fracao_credito_desconhecido=pct_entrada(fracao_desconhecido_pct, "fracao_credito_desconhecido"),
                fracao_credito_simples=pct_entrada(fracao_simples_pct, "fracao_credito_simples"),
                fracao_credito_mei=pct_entrada(fracao_mei_pct, "fracao_credito_mei"),
                base_compras_pct=pct_entrada(base_compras_pct, "base_compras_pct"), criterio_rateio=criterio_rateio,
                periodo_inicio=periodo_inicio.strip() or None, periodo_fim=periodo_fim.strip() or None,
            )
        except ValueError as erro:
            return pagina(422, erro=str(erro), digitado=digitado)
        salvar_parametros(pasta_dados, parametros)
        return RedirectResponse("/simulador?salvo=1", status_code=303)

    @app.get("/simulador/relatorio.{formato}")
    def relatorio(formato: str):
        r = raiz()
        if r is None or formato not in ("xlsx", "csv"):
            raise HTTPException(404)
        sim = simular(carregar_entradas(banco, r), carregar_parametros(pasta_dados))
        if formato == "xlsx":
            corpo = relatorio_xlsx(sim)
            midia = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            corpo, midia = relatorio_csv(sim), "text/csv; charset=utf-8"
        return Response(corpo, media_type=midia,
                        headers={"Content-Disposition": f'attachment; filename="simulacao_cbs.{formato}"'})

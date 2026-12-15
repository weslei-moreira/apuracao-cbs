import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from apuracao_cbs.config.cofre import CofreMemoria
from apuracao_cbs.importacao.modelos import gerar_csv, gerar_xlsx
from apuracao_cbs.rfb.cliente import ClienteReceita
from apuracao_cbs.rfb.token import GerenteToken
from apuracao_cbs.web import importar as modulo_importar
from apuracao_cbs.web.app import criar_app

BRASILIA = timezone(timedelta(hours=-3))
LOJA1 = "12345678000195"
OPS = "cnpj;competencia;natureza;valor_bruto\n" + f"{LOJA1};2026-11;livro;100,00\n"


@pytest.fixture
def ctx(tmp_path, receita):
    def fabrica(config, credenciais):
        t = receita.transporte()
        return ClienteReceita(config, GerenteToken(credenciais, t), t)

    app = criar_app(tmp_path, CofreMemoria(), fabrica, relogio=lambda: datetime(2026, 12, 15, 10, 0, tzinfo=BRASILIA))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.csrf_token
    c.headers["X-CSRF-Token"] = token
    c.post("/configuracao", data={"ambiente": "prr-apuracao-cbs", "cnpj_base": "12345678", "client_id": "id-teste",
                                   "client_secret": "segredo-teste", "csrf_token": token})
    return c, token


def enviar(c, token, conteudo, nome="operacoes_saida.csv", **campos):
    dados = {"csrf_token": token, "tabela": "auto", "acao": "importar"}
    dados.update(campos)
    return c.post("/importar", data=dados, files={"arquivo": (nome, conteudo)})


def test_importar_sem_configuracao_orienta(tmp_path):
    app = criar_app(tmp_path, CofreMemoria(), lambda c, k: None)
    assert "configure" in TestClient(app, base_url="http://127.0.0.1:8765").get("/importar").text.lower()


def test_importar_csv_valido_pelo_nome_do_arquivo(ctx):
    c, token = ctx
    r = enviar(c, token, OPS)
    assert r.status_code == 200 and "Importadas 1 linha" in r.text
    assert "operacoes_saida.csv" in c.get("/importar").text


def test_erro_lista_linha_e_coluna_e_nao_grava(ctx):
    c, token = ctx
    ruim = OPS + f"{LOJA1};2026-13;livro;1,00\n"
    r = enviar(c, token, ruim)
    assert r.status_code == 422 and "Linha 3" in r.text and "competencia" in r.text
    assert "Importadas" not in c.get("/importar").text


def test_conflito_exige_substituir(ctx):
    c, token = ctx
    enviar(c, token, OPS)
    novo = OPS.replace("100,00", "999,00")
    r = enviar(c, token, novo)
    assert r.status_code == 409 and "2026-11" in r.text and "Substituir" in r.text
    assert enviar(c, token, novo, substituir="sim").status_code == 200


def test_acao_validar_nao_grava(ctx):
    c, token = ctx
    r = enviar(c, token, OPS, acao="validar")
    assert r.status_code == 200 and "Nada foi gravado" in r.text
    assert "Importadas" not in c.get("/importar").text


def test_csv_com_nome_desconhecido_pede_a_tabela(ctx):
    c, token = ctx
    assert enviar(c, token, OPS, nome="planilha.csv").status_code == 422
    assert enviar(c, token, OPS, nome="planilha.csv", tabela="operacoes_saida").status_code == 200


def test_xlsx_e_tudo_ou_nada(ctx):
    c, token = ctx
    wb = Workbook()
    wb.remove(wb.active)
    ws = wb.create_sheet("operacoes_saida")
    ws.append(["cnpj", "competencia", "natureza", "valor_bruto"])
    ws.append([LOJA1, "2026-11", "livro", 100])
    ws2 = wb.create_sheet("estabelecimentos")
    ws2.append(["cnpj", "nome", "tipo", "vende"])
    ws2.append(["123", "Loja", "loja", "S"])  # CNPJ inválido
    buf = io.BytesIO()
    wb.save(buf)
    r = enviar(c, token, buf.getvalue(), nome="contabilidade.xlsx")
    assert r.status_code == 422 and "estabelecimentos" in r.text.lower()
    assert "Importadas" not in c.get("/importar").text


def test_exemplo_xlsx_importa_sem_erros(ctx):
    c, token = ctx
    r = enviar(c, token, gerar_xlsx(True), nome="exemplo.xlsx")
    assert r.status_code == 200 and "Importadas" in r.text


def test_downloads_de_modelo_e_exemplo(ctx):
    c, _ = ctx
    r = c.get("/importar/exemplo/operacoes_saida.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert r.content == gerar_csv("operacoes_saida", True)
    assert c.get("/importar/modelo/contabilidade.xlsx").status_code == 200
    assert c.get("/importar/modelo/outra.csv").status_code == 404
    assert c.get("/importar/exemplo/..%2Fsegredo.csv").status_code == 404


def test_importar_sem_csrf_retorna_403(ctx):
    c, _ = ctx
    sem = TestClient(c.app, base_url="http://127.0.0.1:8765")
    r = sem.post("/importar", data={"tabela": "auto", "acao": "importar"}, files={"arquivo": ("operacoes_saida.csv", OPS)})
    assert r.status_code == 403


def test_arquivo_grande_demais_retorna_413(ctx, monkeypatch):
    c, token = ctx
    monkeypatch.setattr(modulo_importar, "MAX_BYTES", 50)
    assert enviar(c, token, OPS + "x" * 100).status_code == 413


def test_nome_do_arquivo_e_escapado_no_historico(ctx):
    c, token = ctx
    enviar(c, token, OPS, nome="<img src=x onerror=alert(1)>operacoes_saida.csv", tabela="operacoes_saida")
    pagina = c.get("/importar").text
    assert "<img src=x" not in pagina and "&lt;img" in pagina


def test_arquivo_nao_e_csv_nem_xlsx(ctx):
    c, token = ctx
    r = enviar(c, token, b"\x00\x01binario", nome="foto.png")
    assert r.status_code == 422


def test_origem_externa_e_barrada_antes_de_ler_o_arquivo(ctx):
    c, token = ctx
    r = c.post("/importar", data={"csrf_token": token, "tabela": "auto", "acao": "importar"},
               files={"arquivo": ("operacoes_saida.csv", OPS)}, headers={"Origin": "https://site-malicioso.example"})
    assert r.status_code == 403


def test_content_length_gigante_e_barrado_antes_de_ler(ctx, monkeypatch):
    c, token = ctx
    monkeypatch.setattr(modulo_importar, "MAX_BYTES", 10)
    monkeypatch.setattr(modulo_importar, "MARGEM_CORPO", 10)
    r = c.post("/importar", data={"csrf_token": token, "tabela": "auto"}, files={"arquivo": ("operacoes_saida.csv", b"x" * 5000)})
    assert r.status_code == 413


def test_planilha_com_falha_na_segunda_aba_nao_grava_a_primeira(ctx, monkeypatch):
    from apuracao_cbs.importacao.servico import ServicoImportacao

    original = ServicoImportacao._inserir
    chamadas = {"n": 0}

    def segunda_falha(con, d, validas, importacao_id, raiz):
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise RuntimeError("falha simulada")
        return original(con, d, validas, importacao_id, raiz)

    monkeypatch.setattr(ServicoImportacao, "_inserir", staticmethod(segunda_falha))
    c, token = ctx
    r = enviar(c, token, gerar_xlsx(True), nome="exemplo.xlsx")
    monkeypatch.undo()
    assert r.status_code == 503 and "nada foi alterado" in r.text.lower()
    assert "exemplo.xlsx" not in c.get("/importar").text  # nada no histórico


def test_csv_com_virgula_como_separador_e_erro_claro(ctx):
    c, token = ctx
    ruim = f"cnpj,competencia,natureza,valor_bruto\n{LOJA1},2026-11,livro,1500,75\n"
    r = enviar(c, token, ruim)
    assert r.status_code == 422 and "mais colunas" in r.text


def test_cnpj_de_outra_raiz_aparece_como_erro(ctx):
    c, token = ctx
    r = enviar(c, token, "cnpj;competencia;natureza;valor_bruto\n04252011000110;2026-11;livro;1,00\n")
    assert r.status_code == 422 and "outra raiz" in r.text


def test_importar_com_sucesso_redireciona(ctx):
    c, token = ctx
    r = c.post("/importar", data={"csrf_token": token, "tabela": "auto", "acao": "importar"},
               files={"arquivo": ("operacoes_saida.csv", OPS)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/importar?importadas=1&substituidas=0"
    assert "Importadas 1 linha(s)." in c.get("/importar?importadas=1&substituidas=0").text
    assert "Importadas" not in c.get("/importar").text
    texto = c.get("/importar?importadas=<b>x</b>&substituidas=2").text
    assert "<b>x</b>" not in texto and "Importadas" not in texto


def test_importar_substituindo_mostra_as_substituidas_depois_do_redirecionamento(ctx):
    c, token = ctx
    enviar(c, token, OPS)
    r = enviar(c, token, OPS.replace("100,00", "5,00"), substituir="sim")
    assert r.status_code == 200 and "Importadas 1 linha(s)." in r.text and "Substituídas 1 linha(s)" in r.text

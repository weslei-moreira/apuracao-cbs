import base64

import httpx

from falso.servidor_receita import ReceitaFalsa

TOKEN_URL = "https://api.receitafederal.gov.br/token"
BASE = "https://api.receitafederal.gov.br/prr-apuracao-cbs/v2"


def basic(cid, segredo):
    return "Basic " + base64.b64encode(f"{cid}:{segredo}".encode()).decode()


def cliente(receita):
    return httpx.Client(transport=receita.transporte())


def pedir_token(c, receita, cid="id-teste", segredo="segredo-teste"):
    return c.post(
        TOKEN_URL,
        headers={"Authorization": basic(cid, segredo)},
        data={"grant_type": "client_credentials"},
    )


def test_token_com_credencial_valida_em_basic():
    receita = ReceitaFalsa()
    r = pedir_token(cliente(receita), receita)
    assert r.status_code == 200
    assert r.json()["access_token"].startswith("tok-")
    assert r.json()["expires_in"] == 3600
    assert receita.tokens_emitidos == 1


def test_token_invalido_retorna_invalid_client_400():
    receita = ReceitaFalsa()
    r = pedir_token(cliente(receita), receita, segredo="errado")
    assert r.status_code == 400
    assert r.json() == {
        "error": "invalid_client",
        "error_description": "Invalid client authentication",
    }


def test_modo_corpo_recusa_basic():
    receita = ReceitaFalsa(modo_auth="corpo")
    r = pedir_token(cliente(receita), receita)
    assert r.status_code == 400


def test_quinta_consulta_do_dia_retorna_429():
    receita = ReceitaFalsa()
    c = cliente(receita)
    token = pedir_token(c, receita).json()["access_token"]
    cabecalho = {"Authorization": f"Bearer {token}"}
    codigos = [
        c.post(f"{BASE}/debitos/12345678", headers=cabecalho, json={"urlRetorno": ""}).status_code
        for _ in range(5)
    ]
    assert codigos == [201, 201, 201, 201, 429]
    outra_api = c.post(f"{BASE}/creditos/12345678", headers=cabecalho, json={"urlRetorno": ""})
    assert outra_api.status_code == 201


def test_download_so_apos_concluida():
    receita = ReceitaFalsa()
    c = cliente(receita)
    token = pedir_token(c, receita).json()["access_token"]
    cabecalho = {"Authorization": f"Bearer {token}"}
    tiquete = c.post(f"{BASE}/debitos/12345678", headers=cabecalho, json={"urlRetorno": ""}).json()[
        "tiqueteSolicitacao"
    ]
    antes = c.get(f"{BASE}/download/{tiquete}", headers=cabecalho)
    assert antes.status_code == 404
    assert antes.json()["codigoErro"] == "ARQUIVO_INDISPONIVEL"
    receita.concluir(tiquete, {"apuracao": []})
    depois = c.get(f"{BASE}/download/{tiquete}", headers=cabecalho)
    assert depois.status_code == 200
    assert depois.json()["urlAssinada"].startswith("https://storage.falso/arquivo/")


def test_arquivo_recusa_authorization():
    receita = ReceitaFalsa()
    c = cliente(receita)
    receita.concluir("TQ-X", {"apuracao": []})
    com = c.get("https://storage.falso/arquivo/TQ-X", headers={"Authorization": "Bearer x"})
    sem = c.get("https://storage.falso/arquivo/TQ-X")
    assert com.status_code == 400
    assert sem.status_code == 200 and sem.json() == {"apuracao": []}


def test_cnpj_com_14_digitos_retorna_400():
    receita = ReceitaFalsa()
    c = cliente(receita)
    token = pedir_token(c, receita).json()["access_token"]
    r = c.post(
        f"{BASE}/debitos/12345678000199",
        headers={"Authorization": f"Bearer {token}"},
        json={"urlRetorno": ""},
    )
    assert r.status_code == 400

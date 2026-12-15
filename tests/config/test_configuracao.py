import json

import pytest

from apuracao_cbs.config.configuracao import (
    Ambiente,
    Configuracao,
    carregar_configuracao,
    salvar_configuracao,
)
from apuracao_cbs.config.cofre import Credenciais


def test_cnpj_base_com_14_digitos_falha():
    with pytest.raises(ValueError):
        Configuracao(ambiente=Ambiente.PRODUCAO, cnpj_base="12345678000199")


def test_url_base_producao_restrita():
    c = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base="12345678")
    assert c.url_base() == "https://api.receitafederal.gov.br/prr-apuracao-cbs/v2"


def test_url_base_producao():
    c = Configuracao(ambiente=Ambiente.PRODUCAO, cnpj_base="12345678")
    assert c.url_base() == "https://api.receitafederal.gov.br/apuracao-cbs/v2"


def test_repr_nao_mostra_secret():
    assert "segredo" not in repr(Credenciais("id", "segredo"))


def test_configuracao_salva_sem_credenciais(tmp_path):
    c = Configuracao(ambiente=Ambiente.PRODUCAO_RESTRITA, cnpj_base="12345678")
    salvar_configuracao(c, tmp_path)
    texto = (tmp_path / "configuracao.json").read_text(encoding="utf-8")
    assert "secret" not in texto.lower()
    assert json.loads(texto)["cnpj_base"] == "12345678"
    assert carregar_configuracao(tmp_path) == c


def test_carregar_sem_arquivo_devolve_none(tmp_path):
    assert carregar_configuracao(tmp_path) is None


def test_cnpj_base_com_digitos_nao_ascii_falha():
    with pytest.raises(ValueError):
        Configuracao(ambiente=Ambiente.PRODUCAO, cnpj_base="\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668")

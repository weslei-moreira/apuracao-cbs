import pytest
from jsonschema import Draft202012Validator

from apuracao_cbs.rfb.schemas import APIS, carregar_schema, validar_retorno


def debito_valido():
    return {
        "tiqueteSolicitacao": "TQ-00000001",
        "ni": "12345678",
        "niConsumidor": "12345678000199",
        "geradoEm": "2026-12-15T10:00:00Z",
        "apuracao": [
            {
                "pa": "11/2026",
                "debitos": [
                    {
                        "origem": 0,
                        "documento": 55,
                        "chave": "1" * 44,
                        "emissao": "2026-11-10T09:00:00Z",
                        "registro": "2026-11-10T09:05:00Z",
                        "atualizacao": "2026-11-10T09:05:00Z",
                        "cbs": {"apurado": 10.5, "saldoDevedor": 10.5},
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize("api", sorted(APIS))
def test_todos_os_schemas_oficiais_sao_validos(api):
    Draft202012Validator.check_schema(carregar_schema(api))


def test_debito_valido_nao_tem_erros():
    assert validar_retorno("debitos", debito_valido()) == []


def test_campo_obrigatorio_ausente_cita_o_campo():
    conteudo = debito_valido()
    del conteudo["tiqueteSolicitacao"]
    erros = validar_retorno("debitos", conteudo)
    assert any("tiqueteSolicitacao" in e for e in erros)


def test_valor_com_tres_casas_decimais_e_erro():
    conteudo = debito_valido()
    conteudo["apuracao"][0]["debitos"][0]["cbs"]["apurado"] = 10.123
    assert validar_retorno("debitos", conteudo)


def test_api_desconhecida_levanta_value_error():
    with pytest.raises(ValueError):
        validar_retorno("inexistente", {})

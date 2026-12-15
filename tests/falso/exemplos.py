"""Arquivos de retorno fictícios, válidos pelos schemas oficiais."""


def debito_valido(tiquete: str = "TQ-00000001") -> dict:
    return {
        "tiqueteSolicitacao": tiquete,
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

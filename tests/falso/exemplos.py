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


def darf_pcont_valido(tiquete: str = "TQ-00000001") -> dict:
    return {
        "tiqueteSolicitacao": tiquete,
        "cdRetorno": "DARF_GERADO",
        "darf": {
            "chavePIX": "chave-pix-ficticia",
            "codigoBarras": "85870000001512345678901234567890123456789012",
            "linkDarfPDF": "https://api.receitafederal.gov.br/darf/ficticio.pdf",
        },
        "informacoesPagamento": {
            "dataVencimento": "2026-08-13",
            "valorDarfPrincipal": 1500.75,
            "valorDarfMulta": 25.10,
            "valorDarfJuros": 10.25,
            "valorDarfTotal": 1536.10,
        },
    }


def darf_rad_valido(tiquete: str = "TQ-00000001") -> dict:
    corpo = darf_pcont_valido(tiquete)
    corpo["informacoesPagamento"] = {
        "dataVencimento": "2026-08-13",
        "valorDarfPrincipal": 115.55,
        "valorDarfTotal": 115.55,
    }
    return corpo

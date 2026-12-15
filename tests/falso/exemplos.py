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


def credito_valido(tiquete: str = "TQ-00000001", chave: str = "2" * 44, pa: str = "11/2026") -> dict:
    return {
        "tiqueteSolicitacao": tiquete, "ni": "12345678", "niConsumidor": "12345678000199",
        "geradoEm": "2026-12-15T10:00:00Z",
        "apuracao": [{"pa": pa, "creditos": [{
            "origem": 0, "documento": 55, "chave": chave,
            "emissao": "2026-11-10T09:00:00Z", "registro": "2026-11-10T09:05:00Z", "atualizacao": "2026-11-10T09:05:00Z",
            "cbs": {"apurado": 50.0, "apropriacao": {
                "apropriado": 40.0, "aApropriar": 10.0,
                "utilizacao": {"utilizado": 30.0, "naoUtilizado": {"saldoCredor": 10.0}}}},
        }]}],
    }


def pagamento_valido(tiquete: str = "TQ-00000001") -> dict:
    return {
        "tiqueteSolicitacao": tiquete, "ni": "12345678", "niConsumidor": "12345678000199",
        "geradoEm": "2026-12-15T10:00:00Z",
        "apuracao": [{"dataArrecadacao": "2026-12-10", "pagamentos": [
            {"numeroDARF": "12345678901234567", "tipo": 2, "niContribuinte": "12345678000199",
             "composicao": [{"sequencial": 1, "pa": "11/2026", "vencimento": "2026-12-15",
                              "principal": 100.0, "multa": 2.5, "juros": 1.25, "total": 103.75}]},
            {"numeroDARF": "12345678901234568", "tipo": 1, "niAdquirente": "12345678000199",
             "composicao": [{"sequencial": 1, "pa": "11/2026", "vencimento": "2026-12-15",
                              "chaveDFE": "3" * 44, "principal": 20.0, "multa": 0.0, "juros": 0.0, "total": 20.0}]},
        ]}],
    }


def recolhimento_valido(tiquete: str = "TQ-00000001") -> dict:
    return {
        "tiqueteSolicitacao": tiquete, "ni": "12345678", "niConsumidor": "12345678000199",
        "geradoEm": "2026-12-15T10:00:00Z",
        "apuracao": [{"dataArrecadacao": "2026-12-10", "pagamentos": [
            {"numeroDARF": "12345678901234569", "tipo": 1,
             "composicao": [{"sequencial": 1, "pa": "11/2026", "vencimento": "2026-12-15",
                              "niFornecedor": "98765432000110", "chaveDFE": "4" * 44,
                              "principal": 15.0, "multa": 0.0, "juros": 0.0, "total": 15.0}]}]}],
    }

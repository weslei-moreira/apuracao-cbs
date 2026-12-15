"""Erros do cliente. As mensagens nunca incluem credenciais, tokens ou URLs assinadas."""


class ErroApuracao(Exception):
    """Erro base do programa."""


class CredenciaisAusentes(ErroApuracao):
    """ID ou Secret não informado."""


class CredenciaisRecusadas(ErroApuracao):
    """A Receita recusou as credenciais ou o token."""


class CotaExcedida(ErroApuracao):
    """Limite da Receita atingido (HTTP 429 ou 2 tokens por hora)."""


class LimiteToken(ErroApuracao):
    """Limite de emissão de token (2 por hora). Não é a cota diária de consultas."""


class RespostaInesperada(ErroApuracao):
    """Resposta fora do contrato documentado."""


class RecusaDefinitiva(RespostaInesperada):
    """A Receita recusou o pedido com um erro de cliente (4xx): nada foi gerado."""

    def __init__(self, mensagem: str, codigo: str | None = None) -> None:
        super().__init__(mensagem)
        self.codigo = codigo


class ArquivoIndisponivel(ErroApuracao):
    """O arquivo de retorno ainda não está disponível ou expirou."""


class PedidoDuplicado(ErroApuracao):
    """Já existe um pedido idêntico de DARF em andamento (ou de resultado incerto)."""

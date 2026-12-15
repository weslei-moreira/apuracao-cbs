import pytest

from falso.servidor_receita import ReceitaFalsa


@pytest.fixture
def receita() -> ReceitaFalsa:
    return ReceitaFalsa()

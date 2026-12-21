import pytest

from apuracao_cbs.config.matrizes import Matriz, MatrizInvalida, Matrizes, validar
from apuracao_cbs.dados.banco import Banco


@pytest.fixture
def m(tmp_path):
    return Matrizes(Banco(tmp_path / "d.db"))


def test_validar_normaliza():
    assert validar(" 9001 ", "12.345.678", "  Matriz   Um ") == Matriz("9001", "12345678", "Matriz Um")


@pytest.mark.parametrize("cod,raiz,sigla", [
    ("", "12345678", "A"), ("a b", "12345678", "A"), ("1" * 21, "12345678", "A"),
    ("1", "1234567", "A"), ("1", "12345678000195", "A"), ("1", "ABCDEFGH", "A"),
    ("1", "12345678", ""), ("1", "12345678", "x" * 31), ("1", "12345678", "a\x00b")])
def test_validar_recusa(cod, raiz, sigla):
    with pytest.raises(MatrizInvalida):
        validar(cod, raiz, sigla)


def test_salvar_listar_atualizar_remover(m):
    assert m.listar() == []
    m.salvar(Matriz("2", "22222222", "BBB"))
    m.salvar(Matriz("1", "90019001", "AAA"))
    assert [x.acronimo for x in m.listar()] == ["AAA", "BBB"]
    m.salvar(Matriz("1", "33333333", "Novo"))  # mesmo código: atualiza
    assert m.listar()[1] == Matriz("1", "33333333", "Novo") or Matriz("1", "33333333", "Novo") in m.listar()
    assert len(m.listar()) == 2
    assert m.remover("1") is True and m.remover("1") is False and len(m.listar()) == 1


def test_raiz_nao_se_repete_em_outro_codigo(m):
    m.salvar(Matriz("1", "90019001", "AAA"))
    with pytest.raises(MatrizInvalida, match="já está cadastrada no código 1"):
        m.salvar(Matriz("2", "90019001", "BBB"))
    m.salvar(Matriz("1", "90019001", "Outro nome"))  # o mesmo código pode repetir a própria raiz
    assert m.listar() == [Matriz("1", "90019001", "Outro nome")]

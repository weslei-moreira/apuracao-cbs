import pytest

from apuracao_cbs.dados.arquivos import ArmazemArquivos


def test_gravar_e_ler_com_acentos(tmp_path):
    armazem = ArmazemArquivos(tmp_path)
    conteudo = {"descricao": "Apuração — crédito", "valores": [1.5, 2.25]}
    caminho = armazem.gravar("debitos", "TQ-1", conteudo)
    assert caminho == "arquivos/debitos/TQ-1.json"
    assert armazem.ler(caminho) == conteudo
    assert "Apuração" in (tmp_path / caminho).read_text(encoding="utf-8")


@pytest.mark.parametrize("tiquete", ["../x", "a/b", "a\\b", "..", ""])
def test_rejeita_tiquete_perigoso(tmp_path, tiquete):
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).gravar("debitos", tiquete, {})


def test_rejeita_api_perigosa(tmp_path):
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).gravar("../fora", "TQ-1", {})


def test_ler_nao_sai_da_pasta(tmp_path):
    (tmp_path.parent / "segredo.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).ler("../segredo.json")

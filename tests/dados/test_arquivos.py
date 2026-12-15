import pytest

from apuracao_cbs.dados.arquivos import ArmazemArquivos


def test_gravar_e_ler_com_acentos(tmp_path):
    armazem = ArmazemArquivos(tmp_path)
    conteudo = {"descricao": "Apuração — crédito", "valores": [1.5, 2.25]}
    caminho = armazem.gravar("debitos", "TQ-1", conteudo)
    assert caminho == "arquivos/debitos/TQ-1.json"
    assert armazem.ler(caminho) == conteudo
    assert "Apuração" in (tmp_path / caminho).read_text(encoding="utf-8")


@pytest.mark.parametrize("tiquete", ["../x", "a/b", "a\\b", "..", "tíquete com espaço"])
def test_tiquete_estranho_vira_nome_seguro_dentro_da_pasta(tmp_path, tiquete):
    caminho = ArmazemArquivos(tmp_path).gravar("debitos", tiquete, {"ok": 1})
    destino = (tmp_path / caminho).resolve()
    assert destino.is_relative_to((tmp_path / "arquivos" / "debitos").resolve()) and destino.exists()


def test_tiquete_vazio_e_rejeitado(tmp_path):
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).gravar("debitos", "", {})


def test_gravar_bruto_preserva_os_bytes(tmp_path):
    bruto = b'{"valor": 10.50, "precisao": 0.1000000000000000055511151231257827}'
    armazem = ArmazemArquivos(tmp_path)
    caminho = armazem.gravar_bruto("debitos", "TQ-1", bruto)
    assert (tmp_path / caminho).read_bytes() == bruto


def test_rejeita_api_perigosa(tmp_path):
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).gravar("../fora", "TQ-1", {})


def test_ler_nao_sai_da_pasta(tmp_path):
    (tmp_path.parent / "segredo.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        ArmazemArquivos(tmp_path).ler("../segredo.json")

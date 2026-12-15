"""Protege o repositório público: nada de credencial, dado real ou arquivo de dados."""

import os
import re
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def versionados() -> list[Path]:
    saida = subprocess.run(
        ["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True, check=False
    )
    if saida.returncode != 0:
        pytest.skip("git indisponível")
    return [RAIZ / linha for linha in saida.stdout.splitlines() if linha]


def texto(arquivo: Path) -> str:
    try:
        return arquivo.read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        return ""


def test_nenhum_arquivo_proibido_versionado():
    proibidos = {".env", ".db", ".sqlite", ".pdf"}
    for arquivo in versionados():
        assert arquivo.suffix.lower() not in proibidos, arquivo.name
        assert arquivo.name != ".env", arquivo.name
        assert "dados" not in arquivo.relative_to(RAIZ).parts[:1], arquivo.name


def test_sem_padrao_de_credencial():
    literal = re.compile(r"client_secret\s*[:=]\s*(?:str\s*=\s*)?[\"']([^\"']{20,})[\"']", re.I)
    for arquivo in versionados():
        conteudo = texto(arquivo)
        assert not literal.search(conteudo), f"possível secret em {arquivo.name}"
        assert ("Bearer " + "ey") not in conteudo, f"possível token em {arquivo.name}"


def test_sem_cnpj_real():
    """Os valores proibidos vêm da variável de ambiente APURACAO_VALORES_PRIVADOS
    (separados por vírgula), nunca do código. Sem a variável, o teste é ignorado."""
    bruto = os.environ.get("APURACAO_VALORES_PRIVADOS", "")
    proibidos = [v.strip() for v in bruto.split(",") if v.strip()]
    if not proibidos:
        pytest.skip("defina APURACAO_VALORES_PRIVADOS para varrer dados reais")
    for arquivo in versionados():
        conteudo = texto(arquivo)
        for valor in proibidos:
            assert valor not in conteudo, arquivo.name


def test_schemas_empacotados_iguais_aos_de_referencia():
    origem = RAIZ / "referencia" / "schemas"
    destino = RAIZ / "src" / "apuracao_cbs" / "rfb" / "dados_schemas"
    nomes = sorted(p.name for p in origem.glob("*.json"))
    assert nomes and nomes == sorted(p.name for p in destino.glob("*.json"))
    for nome in nomes:
        assert (origem / nome).read_bytes() == (destino / nome).read_bytes(), nome

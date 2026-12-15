from apuracao_cbs.config.cofre import CofreMemoria, Credenciais


def test_cofre_memoria_ida_e_volta():
    cofre = CofreMemoria()
    assert cofre.ler() is None
    cofre.gravar(Credenciais("meu-id", "meu-segredo"))
    assert cofre.ler() == Credenciais("meu-id", "meu-segredo")
    cofre.apagar()
    assert cofre.ler() is None

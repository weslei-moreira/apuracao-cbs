import logging


def test_httpx_nao_registra_urls_em_info():
    import apuracao_cbs.rfb.cliente  # noqa: F401

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING

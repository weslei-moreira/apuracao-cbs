"""Ponto de entrada do executável (PyInstaller)."""

import multiprocessing

from apuracao_cbs.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())

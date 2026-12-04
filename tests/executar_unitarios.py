"""Executa a suíte unitária com a conexão padrão do ERP bloqueada."""

from pathlib import Path
import unittest

from database.connection import ativar_modo_teste


def main():
    ativar_modo_teste()
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent))
    resultado = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if resultado.testsRun and resultado.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())

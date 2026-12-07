import os
import unittest
from unittest.mock import patch

import psycopg

from database.diagnostico import CursorMedido, medicao_atual, medir_execucao


class TestDiagnostico(unittest.TestCase):
    def test_desativado_por_padrao(self):
        with patch.dict(os.environ, {"RAUVOTECH_DIAGNOSTICO": "0"}), medir_execucao() as medicao:
            self.assertIsNone(medicao)
            self.assertIsNone(medicao_atual())

    def test_conta_chamadas_e_omite_sql_e_parametros(self):
        cursor = CursorMedido.__new__(CursorMedido)
        with (patch.dict(os.environ, {"RAUVOTECH_DIAGNOSTICO": "1"}),
              patch.object(psycopg.Cursor, "execute") as execute,
              patch.object(psycopg.Cursor, "executemany") as executemany,
              self.assertLogs("rauvotech.desempenho") as log):
            with medir_execucao() as medicao:
                cursor.execute("SQL privado %s", ("valor privado",))
                cursor.executemany("lote privado %s", [(1,), (2,)])
                self.assertEqual(medicao.chamadas_sql, 2)
        execute.assert_called_once_with("SQL privado %s", ("valor privado",))
        executemany.assert_called_once_with("lote privado %s", [(1,), (2,)])
        self.assertIn("execucoes=1", log.output[0])
        self.assertIn("chamadas_sql=2", log.output[0])
        self.assertNotIn("privado", log.output[0])
        self.assertIsNone(medicao_atual())

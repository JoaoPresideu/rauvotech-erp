import unittest
from unittest.mock import patch

import psycopg

from database.connection import DatabaseConnectionError
from database.usuarios import ConsultaUsuarioErro, UsuarioCadastrado, buscar_usuario_por_email


class TestUsuarios(unittest.TestCase):
    def setUp(self):
        self.transaction = self.enterContext(patch("database.usuarios.transaction"))
        self.conexao = self.transaction.return_value.__enter__.return_value
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value

    def test_consulta_parametrizada(self):
        email = "o'connor@example.org"
        cadastro = UsuarioCadastrado(42, "Nome de teste", "funcionario", True, None)
        self.cursor.fetchone.return_value = cadastro

        self.assertEqual(buscar_usuario_por_email(email), cadastro)
        self.cursor.execute.assert_called_once()
        sql, parametros = self.cursor.execute.call_args.args
        self.assertIn("FROM rauvotech.usuarios", sql)
        self.assertIn("WHERE email = %s", sql)
        self.assertNotIn(email, sql)
        self.assertEqual(parametros, (email,))

    def test_sem_resultado(self):
        self.cursor.fetchone.return_value = None
        self.assertIsNone(buscar_usuario_por_email("teste@example.org"))

    def test_falha_de_conexao_ou_consulta_oculta_detalhes(self):
        for ponto, tipo in (
            (self.transaction.return_value.__enter__, DatabaseConnectionError),
            (self.cursor.execute, psycopg.OperationalError),
            (self.transaction.return_value.__exit__, psycopg.OperationalError),
        ):
            with self.subTest(tipo=tipo, ponto=ponto):
                ponto.side_effect = tipo("detalhe interno")
                try:
                    with self.assertRaises(ConsultaUsuarioErro) as erro:
                        buscar_usuario_por_email("teste@example.org")
                    self.assertNotIn("detalhe interno", str(erro.exception))
                    self.assertTrue(erro.exception.__suppress_context__)
                finally:
                    ponto.side_effect = None

import traceback
import unittest
from unittest.mock import MagicMock, patch

import psycopg
from streamlit.errors import StreamlitSecretNotFoundError

from database.connection import DatabaseConnectionError, transaction


class TestConnection(unittest.TestCase):
    def setUp(self):
        self.parameters = dict.fromkeys(
            ("host", "port", "dbname", "user", "password", "sslmode")
        )
        self.secrets = {"database": self.parameters}
        self.connect = self.enterContext(patch("database.connection.psycopg.connect"))
        self.streamlit = self.enterContext(patch("database.connection.st"))
        self.streamlit.secrets = self.secrets

        self.connection = MagicMock(spec=psycopg.Connection)
        self.connection.closed = False
        self.connection.close.side_effect = lambda: setattr(self.connection, "closed", True)
        self.connection.__enter__.side_effect = lambda: psycopg.Connection.__enter__(self.connection)
        self.connection.__exit__.side_effect = lambda *args: psycopg.Connection.__exit__(
            self.connection, *args
        )
        self.connect.return_value = self.connection

    def test_parametros_e_commit(self):
        with transaction() as conn:
            self.assertIs(conn, self.connection)
            conn.execute("SELECT %s", (1,))
            conn.execute.assert_called_once_with("SELECT %s", (1,))
            conn.commit.assert_not_called()

        self.connect.assert_called_once_with(
            **self.parameters, connect_timeout=10, autocommit=False
        )
        self.connection.commit.assert_called_once_with()
        self.connection.rollback.assert_not_called()
        self.connection.close.assert_called_once_with()

    def test_erro_na_operacao_faz_rollback(self):
        with self.assertRaisesRegex(ValueError, "erro na operação"):
            with transaction():
                raise ValueError("erro na operação")

        self.connection.rollback.assert_called_once_with()
        self.connection.commit.assert_not_called()
        self.connection.close.assert_called_once_with()

    def test_falha_no_commit_fecha_conexao(self):
        self.connection.commit.side_effect = psycopg.OperationalError
        with self.assertRaises(psycopg.OperationalError):
            with transaction():
                pass

        self.connection.close.assert_called_once_with()

    def test_configuracao_incompleta_nao_abre_conexao(self):
        del self.parameters["sslmode"]
        with self.assertRaisesRegex(DatabaseConnectionError, "Configuração do banco"):
            with transaction():
                self.fail("A transação não deveria ser iniciada.")

        self.connect.assert_not_called()

    def test_secrets_indisponiveis_nao_abre_conexao(self):
        self.streamlit.secrets = MagicMock()
        self.streamlit.secrets.__getitem__.side_effect = StreamlitSecretNotFoundError("detalhe")
        with self.assertRaisesRegex(DatabaseConnectionError, "Configuração do banco"):
            with transaction():
                self.fail("A transação não deveria ser iniciada.")

        self.connect.assert_not_called()

    def test_erro_de_conexao_oculta_detalhe_do_driver(self):
        self.connect.side_effect = psycopg.OperationalError("detalhe interno")
        with self.assertRaisesRegex(DatabaseConnectionError, "Não foi possível conectar") as erro:
            with transaction():
                self.fail("A transação não deveria ser iniciada.")

        self.assertNotIn("detalhe interno", "".join(traceback.format_exception(erro.exception)))


if __name__ == "__main__":
    unittest.main()

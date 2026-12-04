import sys
import tempfile
import traceback
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import psycopg
from streamlit.errors import StreamlitSecretNotFoundError

from database.connection import DatabaseConnectionError, ativar_modo_teste, transaction
from tests.integration import estoque_concorrencia as cluster


class TestConnection(unittest.TestCase):
    def setUp(self):
        self.parameters = dict.fromkeys(
            ("host", "port", "dbname", "user", "password", "sslmode")
        )
        self.secrets = {"database": self.parameters}
        self.connect = self.enterContext(patch("database.connection.psycopg.connect"))
        self.streamlit = self.enterContext(patch("database.connection.st"))
        self.streamlit.secrets = self.secrets
        # Simula o caminho normal somente com configuração e driver substituídos.
        self.enterContext(patch("database.connection._modo_teste", return_value=False))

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


class TestProtecaoDaConexao(unittest.TestCase):
    def test_bloqueia_antes_das_credenciais_e_do_driver_inclusive_em_thread(self):
        def abrir():
            with transaction():
                self.fail("A conexão padrão não pode ser usada em modo de teste.")

        with (patch("database.connection.os", SimpleNamespace(environ={})),
              patch("database.connection.st") as streamlit,
              patch("database.connection.psycopg.connect") as conectar):
            secrets = PropertyMock(side_effect=AssertionError("Acesso indevido à configuração."))
            type(streamlit).secrets = secrets
            ativar_modo_teste()
            with self.assertRaisesRegex(DatabaseConnectionError, "bloqueada em modo de teste"):
                abrir()
            with ThreadPoolExecutor(max_workers=1) as executor:
                with self.assertRaisesRegex(DatabaseConnectionError, "bloqueada em modo de teste"):
                    executor.submit(abrir).result(timeout=5)
            secrets.assert_not_called()
            conectar.assert_not_called()

    def test_executor_integracao_usa_conexao_explicita_local(self):
        with tempfile.TemporaryDirectory() as pasta:
            binarios = Path(pasta)
            (binarios / "initdb.exe").touch()
            (binarios / "pg_ctl.exe").touch()
            app = MagicMock()
            app.info.server_version = 180000

            def executar_comando(comando, **kwargs):
                if comando[0].name == "initdb.exe":
                    dados = Path(comando[2])
                    app.execute.return_value.fetchone.return_value = (str(dados),)

            def cenario(conectar):
                with self.assertRaisesRegex(DatabaseConnectionError, "bloqueada em modo de teste"):
                    with transaction():
                        self.fail("A conexão padrão deveria ser bloqueada antes do cenário.")
                self.assertIs(conectar(aplicacao=True), app)

            ambiente = SimpleNamespace(environ={})
            with (patch("database.connection.os", ambiente),
                  patch.object(cluster, "os", ambiente),
                  patch.object(sys, "argv", ["integracao", "--pg-bin", str(binarios)]),
                  patch.object(cluster, "porta_livre", return_value=55432),
                  patch.object(cluster.subprocess, "run", side_effect=executar_comando),
                  patch.object(cluster.psycopg, "connect", return_value=app) as driver):
                cluster.main(cenario)

        driver.assert_called_once()
        self.assertEqual(driver.call_args.args, ())
        self.assertEqual(driver.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(driver.call_args.kwargs["hostaddr"], "127.0.0.1")
        self.assertEqual(driver.call_args.kwargs["port"], 55432)
        app.execute.assert_any_call("SHOW data_directory")
        app.execute.assert_any_call("SET ROLE rauvotech_app")


if __name__ == "__main__":
    unittest.main()

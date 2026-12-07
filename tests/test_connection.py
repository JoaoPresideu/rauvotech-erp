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
from database.diagnostico import CursorMedido, Medicao
from tests.integration import estoque_concorrencia as cluster


class TestConnection(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"RAUVOTECH_POOL": "0"}))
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

    def test_diagnostico_mede_conexao_e_transacao_separadamente(self):
        medicao = Medicao()
        with (patch("database.connection.medicao_atual", return_value=medicao),
              patch("database.connection.perf_counter", side_effect=[1, 2, 4, 7])):
            with transaction() as conexao:
                self.assertIs(conexao, self.connection)
        self.connect.assert_called_once_with(
            **self.parameters, connect_timeout=10, autocommit=False, cursor_factory=CursorMedido,
        )
        self.connection.commit.assert_called_once_with()
        self.assertEqual((medicao.conexoes, medicao.transacoes), (1, 1))
        self.assertEqual((medicao.conexao_s, medicao.transacao_s), (1, 3))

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
              patch("database.connection.psycopg.connect") as conectar,
              patch("database.connection.medicao_atual") as medicao):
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
            medicao.assert_not_called()

    def _executar_integracao_simulada(self, cenario, admin, *restritas):
        with tempfile.TemporaryDirectory() as pasta:
            binarios = Path(pasta)
            (binarios / "initdb.exe").touch()
            (binarios / "pg_ctl.exe").touch()
            admin.info.server_version = 180000

            def executar_comando(comando, **kwargs):
                if comando[0].name == "initdb.exe":
                    dados = Path(comando[2])
                    admin.execute.return_value.fetchone.return_value = (str(dados),)
                if restritas and comando[0].name == "pg_ctl.exe" and comando[-1] == "start":
                    opcoes = comando[comando.index("-o") + 1]
                    nome = next(opcao.split("=", 1)[1] for opcao in opcoes.split()
                                if opcao.startswith("cluster_name="))
                    restritas[0].execute.return_value.fetchone.return_value = (nome,)

            fila_restritas = iter(restritas)

            def abrir(*, user, **kwargs):
                return next(fila_restritas) if user == "rauvotech_app" else admin

            ambiente = SimpleNamespace(environ={})
            with (patch("database.connection.os", ambiente),
                  patch.object(cluster, "os", ambiente),
                  patch.object(sys, "argv", ["integracao", "--pg-bin", str(binarios)]),
                  patch.object(cluster, "porta_livre", return_value=55432),
                  patch.object(cluster.subprocess, "run", side_effect=executar_comando),
                  patch.object(cluster.psycopg, "connect", side_effect=abrir) as driver):
                cluster.main(cenario)
        return driver

    def test_executor_integracao_usa_conexao_explicita_local(self):
        app = MagicMock()

        def cenario(conectar):
            with self.assertRaisesRegex(DatabaseConnectionError, "bloqueada em modo de teste"):
                with transaction():
                    self.fail("A conexão padrão deveria ser bloqueada antes do cenário.")
            self.assertIs(conectar(aplicacao=True), app)

        driver = self._executar_integracao_simulada(cenario, app)
        self.assertEqual(driver.call_count, 2)
        self.assertEqual(driver.call_args.args, ())
        self.assertEqual(driver.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(driver.call_args.kwargs["hostaddr"], "127.0.0.1")
        self.assertEqual(driver.call_args.kwargs["port"], 55432)
        app.execute.assert_any_call("SHOW data_directory")
        app.execute.assert_any_call("SET ROLE rauvotech_app")

    def test_executor_identifica_login_restrito_sem_consultar_data_directory(self):
        admin = MagicMock()
        app, outro_cluster = MagicMock(), MagicMock()
        for conexao in (app, outro_cluster):
            conexao.info.server_version = 180000

            def executar(sql, conexao=conexao):
                if sql == "SHOW data_directory":
                    raise psycopg.errors.InsufficientPrivilege("permission denied to examine data_directory")
                return conexao.execute.return_value

            conexao.execute.side_effect = executar
        outro_cluster.execute.return_value.fetchone.return_value = ("outro-cluster",)

        def cenario(conectar):
            admin.execute.assert_any_call("SHOW data_directory")
            self.assertIs(conectar(login_app=True), app)
            self.assertFalse(app.autocommit)
            with self.assertRaisesRegex(RuntimeError, "não pertence ao cluster descartável"):
                conectar(login_app=True)

        driver = self._executar_integracao_simulada(cenario, admin, app, outro_cluster)
        self.assertEqual([chamada.kwargs["user"] for chamada in driver.call_args_list],
                         ["postgres", "rauvotech_app", "rauvotech_app"])
        app.execute.assert_called_once_with("SHOW cluster_name")
        outro_cluster.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from unittest.mock import MagicMock, Mock, PropertyMock, patch

import psycopg
from psycopg._preparing import Prepare, PrepareManager
from psycopg.pq import ExecStatus, TransactionStatus
from psycopg_pool import TooManyRequests

from database import connection as db
from database.diagnostico import CursorMedido, Medicao


class TestPool(unittest.TestCase):
    def setUp(self):
        self.cursor = self.enterContext(patch.object(db.psycopg, "Cursor"))
        self.abrir = Mock(side_effect=self.nova_conexao)

    def nova_conexao(self, **kwargs):
        conexao = MagicMock(spec=psycopg.Connection)
        conexao.pgconn = Mock()
        conexao._prepared = PrepareManager()
        conexao.pgconn.transaction_status = TransactionStatus.IDLE
        conexao.closed = False

        def fechar():
            conexao.closed = True
            conexao.pgconn.transaction_status = TransactionStatus.UNKNOWN

        conexao.close.side_effect = fechar
        return conexao

    def test_reutiliza_e_mede_emprestimos_separadamente(self):
        medicao = Medicao()
        with db._criar_pool(self.abrir, max_size=1) as pool:
            with patch.object(db, "medicao_atual", return_value=medicao):
                with db._transacao_pool(pool) as primeira:
                    pass
                with db._transacao_pool(pool) as segunda:
                    self.assertIs(primeira, segunda)
            self.abrir.assert_called_once_with(cursor_factory=CursorMedido)
            self.assertEqual(primeira.commit.call_count, 2)
            primeira.rollback.assert_not_called()
            primeira.close.assert_not_called()
        self.assertEqual((medicao.conexoes, medicao.emprestimos, medicao.transacoes), (1, 2, 2))
        self.assertGreaterEqual(medicao.espera_pool_s, medicao.conexao_s)

    def test_rollback_e_restauracao_antes_do_proximo_emprestimo(self):
        with db._criar_pool(self.abrir, max_size=1) as pool:
            with self.assertRaisesRegex(ValueError, "operação"):
                with db._transacao_pool(pool) as primeira:
                    primeira.autocommit = True
                    primeira.isolation_level = psycopg.IsolationLevel.SERIALIZABLE
                    primeira.read_only = True
                    primeira.deferrable = True
                    raise ValueError("operação")
            primeira.rollback.assert_called_once_with()
            primeira.commit.assert_not_called()
            with db._transacao_pool(pool) as segunda:
                self.assertIs(segunda, primeira)
                self.assertFalse(segunda.autocommit)
                self.assertIsNone(segunda.isolation_level)
                self.assertIsNone(segunda.read_only)
                self.assertIsNone(segunda.deferrable)
                self.cursor.return_value.__enter__.return_value.execute.assert_called_once_with(
                    "DISCARD ALL", prepare=False,
                )

    def test_falha_de_reset_descarta_e_oculta_detalhe(self):
        execute = self.cursor.return_value.__enter__.return_value.execute
        execute.side_effect = [psycopg.OperationalError("detalhe privado"), None]
        with self.assertLogs("psycopg.pool", "WARNING") as log:
            with db._criar_pool(self.abrir, max_size=1) as pool:
                with db._transacao_pool(pool) as primeira:
                    pass
                with db._transacao_pool(pool) as segunda:
                    self.assertIsNot(primeira, segunda)
                primeira.close.assert_called_once()
        self.assertNotIn("detalhe privado", " ".join(log.output))

    def test_discard_repetido_invalida_instrucoes_preparadas_no_cliente(self):
        conexao = self.nova_conexao()
        cache = conexao._prepared
        descarte = Mock(query=b"DISCARD ALL", types=())
        consulta = Mock(query=b"SELECT 42", types=())
        resultado = Mock(status=ExecStatus.COMMAND_OK, command_status=b"DISCARD ALL")

        def executar_descarte(*args, **kwargs):
            # O cursor 3.3.9 só valida o resultado quando recebe uma chave nova.
            chave = cache.maybe_add_to_cache(descarte, Prepare.NO, b"")
            if chave is not None:
                cache.validate(chave, Prepare.NO, b"", [resultado])

        self.cursor.return_value.__enter__.return_value.execute.side_effect = executar_descarte
        db._limpar_sessao(conexao)
        cache.maybe_add_to_cache(consulta, Prepare.SHOULD, b"_pg3_0")
        self.assertEqual(cache.get(consulta), (Prepare.YES, b"_pg3_0"))
        db._limpar_sessao(conexao)
        self.assertEqual(cache.get(consulta, prepare=True)[0], Prepare.SHOULD)

    def test_falha_no_commit_descarta_sem_repetir(self):
        with db._criar_pool(self.abrir, max_size=1) as pool:
            with self.assertRaises(psycopg.OperationalError):
                with db._transacao_pool(pool) as primeira:
                    primeira.execute("escrita simulada")
                    primeira.commit.side_effect = psycopg.OperationalError
            primeira.execute.assert_called_once()
            primeira.commit.assert_called_once()
            primeira.rollback.assert_not_called()
            primeira.close.assert_called_once()
            with db._transacao_pool(pool) as segunda:
                self.assertIsNot(primeira, segunda)

    def test_conexao_quebrada_durante_operacao_e_substituida(self):
        with db._criar_pool(self.abrir, max_size=1) as pool:
            with self.assertRaises(psycopg.OperationalError):
                with db._transacao_pool(pool) as primeira:
                    primeira.rollback.side_effect = psycopg.OperationalError
                    raise psycopg.OperationalError
            primeira.close.assert_called_once()
            with db._transacao_pool(pool) as segunda:
                self.assertIsNot(primeira, segunda)

    def test_timeout_e_fila_saturada(self):
        with db._criar_pool(self.abrir, max_size=1, max_waiting=1, timeout=0.3) as pool:
            with db._transacao_pool(pool):
                with self.assertRaisesRegex(db.DatabaseConnectionError, "Pool PostgreSQL indisponível"):
                    with db._transacao_pool(pool):
                        self.fail("O único empréstimo está ocupado.")
                with ThreadPoolExecutor(max_workers=1) as executor:
                    espera = executor.submit(pool.getconn, timeout=1)
                    # A guarda de saturação do pool é determinística sob o lock da fila.
                    prazo = monotonic() + 0.8
                    while not pool.get_stats()["requests_waiting"] and monotonic() < prazo:
                        sleep(0.001)
                    self.assertEqual(pool.get_stats()["requests_waiting"], 1)
                    with self.assertRaises(TooManyRequests):
                        pool.getconn()
                self.assertIsInstance(espera.exception(), psycopg.OperationalError)

    def test_usuarios_concorrentes_recebem_conexoes_distintas(self):
        def trabalhar():
            with db._transacao_pool(pool) as segunda:
                return segunda

        with db._criar_pool(self.abrir, max_size=2) as pool, ThreadPoolExecutor(max_workers=1) as executor:
            with db._transacao_pool(pool) as primeira:
                self.assertIsNot(primeira, executor.submit(trabalhar).result(timeout=5))

    def test_modo_teste_bloqueia_pool_ja_inicializado_e_worker(self):
        with (patch.dict(os.environ, {"RAUVOTECH_POOL": "1"}),
              patch.object(db, "_pool", None), patch.object(db, "st") as streamlit,
              patch.object(db.psycopg, "connect") as driver, patch.object(db.atexit, "register")):
            # Somente a construção preguiçosa usa o ambiente simulado sem a proteção.
            streamlit.secrets = {"database": dict(host="fixture.invalid", port=5432, dbname="fixture",
                                                 user="rauvotech_app", password="fixture", sslmode="require")}
            with patch.object(db, "_modo_teste", return_value=False):
                pool = db._pool_oficial()
                self.assertIs(db._pool_oficial(), pool)
            with pool, patch.object(pool, "getconn") as emprestar:
                secrets = PropertyMock(side_effect=AssertionError("Configuração acessada em modo de teste."))
                type(streamlit).secrets = secrets
                with ThreadPoolExecutor(max_workers=1) as executor:
                    def trabalhar():
                        with db.transaction():
                            self.fail("Pool oficial disponível em modo de teste.")

                    with self.assertRaisesRegex(db.DatabaseConnectionError, "bloqueada"):
                        executor.submit(trabalhar).result(timeout=5)
                    with self.assertRaisesRegex(db.DatabaseConnectionError, "bloqueada"):
                        executor.submit(pool.connection_class.connect).result(timeout=5)
                emprestar.assert_not_called()
                driver.assert_not_called()
                secrets.assert_not_called()

    def test_modo_direto_nao_consulta_pool(self):
        conexao = self.nova_conexao()
        with (patch.dict(os.environ, {"RAUVOTECH_POOL": "0"}),
              patch.object(db, "_modo_teste", return_value=False),
              patch.object(db, "_parametros", return_value={}),
              patch.object(db, "_abrir_oficial", return_value=conexao),
              patch.object(db, "_pool_oficial") as pool):
            with db.transaction() as direta:
                self.assertIs(direta, conexao)
            pool.assert_not_called()
            conexao.close.assert_called_once()

    def test_api_publica_usa_pool_quando_habilitado(self):
        with (db._criar_pool(self.abrir, max_size=1) as pool,
              patch.dict(os.environ, {"RAUVOTECH_POOL": "1"}),
              patch.object(db, "_modo_teste", return_value=False),
              patch.object(db, "_pool_oficial", return_value=pool),
              patch.object(db, "_transacao_direta") as direta):
            with db.transaction() as primeira:
                pass
            with db.transaction() as segunda:
                self.assertIs(segunda, primeira)
            direta.assert_not_called()

    def test_pool_recusa_porta_transacional_e_usuario_privilegiado(self):
        for parametros in ({"port": 6543, "user": "rauvotech_app"}, {"port": 5432, "user": "postgres"}):
            with (self.subTest(parametros=parametros), patch.object(db, "_pool", None),
                  patch.object(db, "_modo_teste", return_value=False),
                  patch.object(db, "_parametros", return_value=parametros),
                  patch.object(db, "_criar_pool") as criar):
                with self.assertRaisesRegex(db.DatabaseConnectionError, "pool do ERP exige"):
                    db._pool_oficial()
                criar.assert_not_called()

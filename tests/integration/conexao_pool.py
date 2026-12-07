"""Valida o pool com login restrito em um PostgreSQL local descartável."""

from functools import partial

import psycopg

from database.connection import _criar_pool, _transacao_pool
from tests.integration import estoque_concorrencia as cluster


class DesfazerOperacao(Exception):
    pass


def testar(conectar):
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app LOGIN")

    abrir = partial(conectar, login_app=True, options="-c statement_timeout=20s -c timezone=UTC")
    with _criar_pool(abrir, max_size=1) as pool:
        # Registra o primeiro DISCARD ALL antes que exista uma instrução preparada.
        with _transacao_pool(pool) as conexao:
            pid = conexao.info.backend_pid
        with _transacao_pool(pool) as primeira:
            cluster.exigir(primeira.info.backend_pid == pid, "O backend deveria ser reutilizado.")
            cluster.exigir(primeira.execute("SELECT session_user, current_user").fetchone()
                           == ("rauvotech_app", "rauvotech_app"), "Login local inesperado.")
            search_path = primeira.execute("SHOW search_path").fetchone()
            primeira.execute("SET search_path TO pg_catalog")
            primeira.execute("LISTEN teste_pool")
            primeira.execute("SELECT pg_advisory_lock(1204)")
            primeira.execute("SELECT 42", prepare=True)

        with conectar() as admin:
            # A limpeza é assíncrona. O segundo empréstimo abaixo aguarda sua conclusão.
            with _transacao_pool(pool) as segunda:
                cluster.exigir(segunda.info.backend_pid == pid, "O backend deveria ser reutilizado.")
                cluster.exigir(segunda.execute("SHOW search_path").fetchone() == search_path,
                               "search_path vazou entre empréstimos.")
                cluster.exigir(segunda.execute("SELECT pg_listening_channels()").fetchall() == [],
                               "LISTEN vazou entre empréstimos.")
                cluster.exigir(segunda.execute("SELECT name FROM pg_prepared_statements").fetchall() == [],
                               "Uma instrução preparada vazou entre empréstimos.")
                cluster.exigir(segunda.execute("SELECT 42", prepare=True).fetchone() == (42,),
                               "Uma instrução descartada não pôde ser preparada novamente.")
                cluster.exigir(admin.execute("SELECT pg_try_advisory_lock(1204)").fetchone() == (True,),
                               "Um bloqueio de sessão vazou entre empréstimos.")

        try:
            with _transacao_pool(pool) as conexao:
                conexao.isolation_level = psycopg.IsolationLevel.SERIALIZABLE
                conexao.read_only = True
                conexao.deferrable = True
                conexao.execute("SELECT 1")
                raise DesfazerOperacao
        except DesfazerOperacao:
            pass

        try:
            with _transacao_pool(pool) as conexao:
                cluster.exigir(conexao.info.backend_pid == pid and not conexao.autocommit
                               and conexao.isolation_level is None and conexao.read_only is None
                               and conexao.deferrable is None, "Configuração transacional residual.")
                with conectar() as admin:
                    cluster.exigir(admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone() == (True,),
                                   "Não foi possível encerrar o backend local.")
                conexao.execute("SELECT 1")
        except psycopg.OperationalError:
            pass
        else:
            raise RuntimeError("A conexão encerrada continuou aceitando consultas.")

        with _transacao_pool(pool) as conexao:
            cluster.exigir(conexao.info.backend_pid != pid and conexao.execute("SELECT 1").fetchone() == (1,),
                           "O pool não substituiu a conexão encerrada.")
    print("Aprovado: reutilização, limpeza, rollback e reposição de conexão local.")


if __name__ == "__main__":
    cluster.main(testar, __doc__)

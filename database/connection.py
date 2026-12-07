"""Conexões e transações PostgreSQL para os módulos do ERP."""

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
import os
from threading import Lock
from time import perf_counter

import psycopg
from psycopg.rows import tuple_row
from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout, TooManyRequests
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from database.diagnostico import CursorMedido, medicao_atual


class DatabaseConnectionError(RuntimeError):
    """Falha ao configurar ou estabelecer a conexão com o banco."""


_pool = None
_pool_lock = Lock()


def ativar_modo_teste() -> None:
    """Bloqueia a conexão padrão no processo e nos subprocessos que herdam o ambiente."""
    os.environ["RAUVOTECH_MODO_TESTE"] = "1"


def _modo_teste() -> bool:
    return os.environ.get("RAUVOTECH_MODO_TESTE") == "1"


def _exigir_modo_normal():
    if _modo_teste():
        raise DatabaseConnectionError("Conexão padrão bloqueada em modo de teste. Use a conexão de teste explícita.")


def _parametros():
    _exigir_modo_normal()
    try:
        settings = st.secrets["database"]
        return {
            key: settings[key]
            for key in ("host", "port", "dbname", "user", "password", "sslmode")
        }
    except (KeyError, TypeError, StreamlitSecretNotFoundError):
        raise DatabaseConnectionError("Configuração do banco de dados inválida.") from None


def _abrir_oficial(parameters, **kwargs):
    _exigir_modo_normal()
    try:
        connection = psycopg.connect(**parameters, connect_timeout=10, autocommit=False, **kwargs)
    except (psycopg.Error, TypeError, ValueError):
        raise DatabaseConnectionError("Não foi possível conectar ao banco de dados.") from None
    if _modo_teste():
        connection.close()
        _exigir_modo_normal()
    return connection


@contextmanager
def _transacao_direta(abrir):
    medicao = medicao_atual()
    inicio = perf_counter() if medicao is not None else None
    connection = abrir(**({"cursor_factory": CursorMedido} if medicao is not None else {}))
    if medicao is not None:
        medicao.conexoes += 1
        medicao.conexao_s += perf_counter() - inicio
        inicio = perf_counter()
        medicao.transacoes += 1
    try:
        with connection:
            yield connection
    finally:
        if medicao is not None:
            medicao.transacao_s += perf_counter() - inicio
        if not connection.closed:
            connection.close()


def _limpar_sessao(connection):
    try:
        connection.autocommit = True
        # No Psycopg 3.3.9, um DISCARD ALL repetido pode pular a invalidação do cache.
        connection._prepared.clear()
        with psycopg.Cursor(connection) as cursor:
            cursor.execute("DISCARD ALL", prepare=False)
        connection.isolation_level = None
        connection.read_only = None
        connection.deferrable = None
        connection.row_factory = tuple_row
        connection.cursor_factory = CursorMedido
        connection.prepare_threshold = 5
        connection.prepared_max = 100
        connection.autocommit = False
    except Exception:
        raise DatabaseConnectionError("Não foi possível limpar a sessão PostgreSQL.") from None


def _criar_pool(abrir, *, max_size=4, max_waiting=8, timeout=12, validar=None):
    class ConexaoMedida(psycopg.Connection):
        @classmethod
        def connect(cls, conninfo="", **kwargs):
            inicio = perf_counter()
            connection = abrir(cursor_factory=CursorMedido)
            connection._rauvotech_abertura_s = perf_counter() - inicio
            return connection

    def reset(connection):
        if validar is not None:
            validar()
        _limpar_sessao(connection)

    return ConnectionPool(
        connection_class=ConexaoMedida, min_size=0, max_size=max_size,
        max_waiting=max_waiting, timeout=timeout, reconnect_timeout=15,
        reset=reset, open=True,
    )


def _pool_oficial():
    global _pool
    with _pool_lock:
        _exigir_modo_normal()
        if _pool is None:
            parameters = _parametros()
            if str(parameters["port"]) == "6543":
                raise DatabaseConnectionError("O pool do ERP exige um endpoint PostgreSQL de sessão.")
            if str(parameters["user"]).split(".", 1)[0] != "rauvotech_app":
                raise DatabaseConnectionError("O pool do ERP exige o usuário restrito rauvotech_app.")
            _exigir_modo_normal()
            _pool = _criar_pool(
                lambda **kwargs: _abrir_oficial(parameters, **kwargs), validar=_exigir_modo_normal,
            )
            atexit.register(_pool.close)
        return _pool


@contextmanager
def _transacao_pool(pool, *, validar=None):
    medicao = medicao_atual()
    inicio = perf_counter() if medicao is not None else None
    if validar is not None:
        validar()
    try:
        connection = pool.getconn()
    except (PoolClosed, PoolTimeout, TooManyRequests):
        raise DatabaseConnectionError("Pool PostgreSQL indisponível para obter uma conexão.") from None
    finally:
        if medicao is not None:
            medicao.espera_pool_s += perf_counter() - inicio
    try:
        if validar is not None:
            validar()
        abertura = connection._rauvotech_abertura_s
        connection._rauvotech_abertura_s = None
        if medicao is not None:
            medicao.emprestimos += 1
            if abertura is not None:
                medicao.conexoes += 1
                medicao.conexao_s += abertura
            medicao.transacoes += 1
            inicio = perf_counter()
        try:
            yield connection
        except BaseException:
            try:
                connection.rollback()
            except Exception:
                connection.close()
            raise
        else:
            try:
                connection.commit()
            except BaseException:
                connection.close()
                raise
        finally:
            if medicao is not None:
                medicao.transacao_s += perf_counter() - inicio
    finally:
        pool.putconn(connection)


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """Confirma ou desfaz uma operação com uma conexão exclusiva."""
    _exigir_modo_normal()
    if os.environ.get("RAUVOTECH_POOL") == "1":
        operacao = _transacao_pool(_pool_oficial(), validar=_exigir_modo_normal)
    else:
        parameters = _parametros()
        operacao = _transacao_direta(lambda **kwargs: _abrir_oficial(parameters, **kwargs))
    with operacao as connection:
        yield connection

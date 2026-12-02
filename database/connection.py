"""Conexões e transações PostgreSQL para os módulos do ERP."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


class DatabaseConnectionError(RuntimeError):
    """Falha ao configurar ou estabelecer a conexão com o banco."""


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """Abre uma conexão por operação e confirma ou desfaz a transação ao sair."""
    try:
        settings = st.secrets["database"]
        parameters = {
            key: settings[key]
            for key in ("host", "port", "dbname", "user", "password", "sslmode")
        }
    except (KeyError, TypeError, StreamlitSecretNotFoundError):
        raise DatabaseConnectionError("Configuração do banco de dados inválida.") from None

    try:
        connection = psycopg.connect(**parameters, connect_timeout=10, autocommit=False)
    except (psycopg.Error, TypeError, ValueError):
        raise DatabaseConnectionError("Não foi possível conectar ao banco de dados.") from None

    try:
        with connection:
            yield connection
    finally:
        if not connection.closed:
            connection.close()

"""Métricas agregadas de uma execução, sem texto SQL ou dados do usuário."""

import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter

import psycopg


@dataclass
class Medicao:
    conexoes: int = 0
    emprestimos: int = 0
    transacoes: int = 0
    chamadas_sql: int = 0
    conexao_s: float = 0
    espera_pool_s: float = 0
    transacao_s: float = 0


_atual = ContextVar("rauvotech_medicao", default=None)
_log = logging.getLogger("rauvotech.desempenho")


@contextmanager
def medir_execucao():
    if os.environ.get("RAUVOTECH_DIAGNOSTICO") != "1":
        yield
        return

    medicao = Medicao()
    token = _atual.set(medicao)
    inicio = perf_counter()
    try:
        yield medicao
    finally:
        _atual.reset(token)
        _log.warning(
            "execucoes=1 conexoes_fisicas=%d emprestimos=%d transacoes=%d chamadas_sql=%d "
            "abertura_fisica_ms=%.3f espera_pool_ms=%.3f transacao_ms=%.3f execucao_ms=%.3f",
            medicao.conexoes, medicao.emprestimos, medicao.transacoes, medicao.chamadas_sql,
            medicao.conexao_s * 1000, medicao.espera_pool_s * 1000,
            medicao.transacao_s * 1000, (perf_counter() - inicio) * 1000,
        )


def medicao_atual():
    return _atual.get()


class CursorMedido(psycopg.Cursor):
    def execute(self, *args, **kwargs):
        medicao = medicao_atual()
        if medicao is not None:
            medicao.chamadas_sql += 1
        return super().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        medicao = medicao_atual()
        if medicao is not None:
            medicao.chamadas_sql += 1
        return super().executemany(*args, **kwargs)

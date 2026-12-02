"""Consulta de usuários previamente cadastrados no ERP."""

from dataclasses import dataclass, field

import psycopg
from psycopg.rows import class_row

from database.connection import DatabaseConnectionError, transaction


class ConsultaUsuarioErro(RuntimeError):
    """Não foi possível consultar o cadastro de acesso."""


@dataclass(frozen=True)
class UsuarioCadastrado:
    id: int
    nome: str
    perfil: str
    ativo: bool
    google_sub: str | None = field(repr=False)


def buscar_usuario_por_email(email: str) -> UsuarioCadastrado | None:
    try:
        with transaction() as conexao:
            with conexao.cursor(row_factory=class_row(UsuarioCadastrado)) as cursor:
                cursor.execute(
                    """
                    SELECT id, nome, perfil, ativo, google_sub
                    FROM rauvotech.usuarios
                    WHERE email = %s
                    """,
                    (email,),
                )
                return cursor.fetchone()
    except (DatabaseConnectionError, psycopg.Error):
        raise ConsultaUsuarioErro("Não foi possível consultar o cadastro de acesso.") from None

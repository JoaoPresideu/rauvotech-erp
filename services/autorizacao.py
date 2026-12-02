"""Regras de acesso ao ERP para identidades autenticadas pelo Google."""

from collections.abc import Mapping
from dataclasses import dataclass

from database.usuarios import buscar_usuario_por_email


@dataclass(frozen=True)
class UsuarioAutorizado:
    id: int
    nome: str
    perfil: str


def autorizar_usuario(identidade: Mapping[str, object]) -> UsuarioAutorizado | None:
    if identidade.get("is_logged_in") is not True:
        return None
    if identidade.get("iss") not in ("https://accounts.google.com", "accounts.google.com"):
        return None
    if identidade.get("email_verified") is not True:
        return None

    email = identidade.get("email")
    google_sub = identidade.get("sub")
    if not isinstance(email, str) or email.strip().find("@") <= 0:
        return None
    if not isinstance(google_sub, str) or not google_sub.strip():
        return None

    usuario = buscar_usuario_por_email(email.strip().lower())
    if usuario is None or not usuario.ativo:
        return None
    if usuario.perfil not in ("administrador", "gestor", "funcionario"):
        return None
    if usuario.google_sub is not None and usuario.google_sub != google_sub:
        return None

    return UsuarioAutorizado(id=usuario.id, nome=usuario.nome, perfil=usuario.perfil)

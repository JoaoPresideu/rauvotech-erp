"""Permissões, validação e tratamento de falhas do módulo de cadastros."""

import re
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

from psycopg import Error, errors

from database import cadastros as repositorio
from database.connection import DatabaseConnectionError
from services.autorizacao import UsuarioAutorizado


class CadastroErro(RuntimeError):
    """Erro que pode ser exibido ao usuário do módulo."""


PERMISSOES = {
    "administrador": frozenset({"consultar", "criar", "editar", "alterar_situacao", "excluir"}),
    "gestor": frozenset({"consultar", "criar", "editar", "alterar_situacao"}),
    "funcionario": frozenset({"consultar"}),
}

_DUPLICIDADES = {
    "clientes": "Já existe um cliente com esse documento.",
    "fornecedores": "Já existe um fornecedor com esse documento.",
    "categorias": "Já existe uma categoria com esse nome.",
    "produtos": "Já existe um produto com esse SKU.",
}


def pode(usuario: UsuarioAutorizado | None, operacao: str) -> bool:
    return isinstance(usuario, UsuarioAutorizado) and operacao in PERMISSOES.get(usuario.perfil, ())


def _exigir(usuario: UsuarioAutorizado, operacao: str, entidade: str) -> None:
    if not pode(usuario, operacao):
        raise CadastroErro("Seu perfil não tem permissão para esta operação.")
    if entidade not in repositorio.CAMPOS:
        raise CadastroErro("Tipo de cadastro inválido.")


@contextmanager
def _tratar_banco(entidade: str, *, exclusao: bool = False):
    try:
        yield
    except errors.UniqueViolation:
        raise CadastroErro(_DUPLICIDADES.get(entidade, "Já existe um cadastro com esses dados.")) from None
    except repositorio.CategoriaIndisponivel:
        raise CadastroErro("Selecione uma categoria ativa para o produto.") from None
    except errors.ForeignKeyViolation:
        if exclusao:
            raise CadastroErro("O registro possui vínculos e não pode ser excluído. Use a inativação.") from None
        raise CadastroErro("A categoria selecionada não existe mais. Atualize a consulta.") from None
    except (errors.CheckViolation, errors.NotNullViolation, errors.NumericValueOutOfRange):
        raise CadastroErro("Os dados informados não atendem às restrições do cadastro.") from None
    except (DatabaseConnectionError, Error):
        raise CadastroErro("Não foi possível confirmar o resultado da operação. Consulte os cadastros antes de repetir.") from None


def _texto(valor, campo: str, *, obrigatorio: bool = False) -> str | None:
    if valor is None:
        valor = ""
    if not isinstance(valor, str) or "\x00" in valor:
        raise CadastroErro(f"Informe um valor válido para {campo}.")
    valor = valor.strip()
    if obrigatorio and not valor:
        raise CadastroErro(f"Informe {campo}.")
    return valor or None


def _moeda(valor, campo: str) -> Decimal:
    texto = str(valor).strip()
    if not re.fullmatch(r"[0-9]{1,12}(?:[,.][0-9]{1,2})?", texto):
        raise CadastroErro(f"Informe {campo} entre 0 e 999999999999,99, com até duas casas decimais.")
    return Decimal(texto.replace(",", "."))


def _inteiro(valor, campo: str, minimo: int, maximo: int) -> int:
    texto = str(valor).strip()
    if not re.fullmatch(r"[0-9]{1,19}", texto) or not minimo <= int(texto) <= maximo:
        raise CadastroErro(f"Informe {campo} como número inteiro entre {minimo} e {maximo}.")
    return int(texto)


def _validar(entidade: str, dados: dict) -> dict:
    resultado = {"nome": _texto(dados.get("nome"), "o nome", obrigatorio=True)}
    if entidade in ("clientes", "fornecedores"):
        documento = _texto(dados.get("documento"), "documento")
        if documento:
            documento = re.sub(r"[./\-\s]", "", documento).upper()
            if not re.fullmatch(r"(?:[0-9]{11}|[0-9A-Z]{12}[0-9]{2})", documento):
                raise CadastroErro("Informe um CPF ou CNPJ no formato válido.")
        email = _texto(dados.get("email"), "e-mail")
        if email and not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", email):
            raise CadastroErro("Informe um e-mail válido.")
        telefone = _texto(dados.get("telefone"), "telefone")
        if telefone and not (
            re.fullmatch(r"\+?[0-9().\s-]+", telefone)
            and 8 <= len(re.findall(r"[0-9]", telefone)) <= 15
        ):
            raise CadastroErro("Informe um telefone com 8 a 15 dígitos, com DDD quando aplicável.")
        resultado.update(documento=documento, email=email, telefone=telefone)
    elif entidade == "produtos":
        resultado.update(
            sku=_texto(dados.get("sku"), "o SKU", obrigatorio=True).upper(),
            categoria_id=_inteiro(dados.get("categoria_id"), "a categoria", 1, 2**63 - 1),
            preco_venda=_moeda(dados.get("preco_venda"), "o preço de venda"),
            estoque_minimo=_inteiro(dados.get("estoque_minimo", 0), "o estoque mínimo", 0, 2**31 - 1),
        )
    elif entidade == "servicos":
        resultado.update(
            descricao=_texto(dados.get("descricao"), "descrição"),
            preco=_moeda(dados.get("preco"), "o preço"),
        )
    return resultado


def listar(usuario: UsuarioAutorizado, entidade: str, busca: str, ativo: bool | None,
           *, limite: int = 26, deslocamento: int = 0):
    _exigir(usuario, "consultar", entidade)
    termo = _texto(busca, "pesquisa") or ""
    with _tratar_banco(entidade):
        return repositorio.listar(entidade, termo, ativo, limite, deslocamento)


def listar_categorias(usuario: UsuarioAutorizado):
    _exigir(usuario, "consultar", "categorias")
    with _tratar_banco("categorias"):
        return repositorio.listar_categorias()


def criar(usuario: UsuarioAutorizado, entidade: str, dados: dict) -> int:
    _exigir(usuario, "criar", entidade)
    valores = _validar(entidade, dados)
    with _tratar_banco(entidade):
        return repositorio.inserir(entidade, valores)


def _atualizar(entidade: str, registro_id: int, versao: datetime, dados: dict) -> None:
    with _tratar_banco(entidade):
        if not repositorio.atualizar(entidade, registro_id, versao, dados):
            raise CadastroErro("O registro mudou ou foi excluído. Atualize a consulta.")


def editar(usuario: UsuarioAutorizado, entidade: str, registro_id: int, versao: datetime, dados: dict) -> None:
    _exigir(usuario, "editar", entidade)
    _atualizar(entidade, registro_id, versao, _validar(entidade, dados))


def alterar_situacao(usuario: UsuarioAutorizado, entidade: str, registro_id: int,
                     versao: datetime, ativo: bool) -> None:
    _exigir(usuario, "alterar_situacao", entidade)
    if type(ativo) is not bool:
        raise CadastroErro("Situação do cadastro inválida.")
    _atualizar(entidade, registro_id, versao, {"ativo": ativo})


def excluir(usuario: UsuarioAutorizado, entidade: str, registro_id: int,
            versao: datetime, *, confirmado: bool = False) -> None:
    _exigir(usuario, "excluir", entidade)
    if confirmado is not True:
        raise CadastroErro("Confirme a exclusão definitiva do registro.")
    with _tratar_banco(entidade, exclusao=True):
        if not repositorio.excluir(entidade, registro_id, versao):
            raise CadastroErro("O registro mudou ou foi excluído. Atualize a consulta.")

"""Operações PostgreSQL sobre as cinco tabelas do módulo de cadastros."""

from datetime import datetime

from psycopg import sql
from psycopg.rows import dict_row

from database.connection import transaction


CAMPOS = {
    "clientes": ("nome", "documento", "email", "telefone"),
    "fornecedores": ("nome", "documento", "email", "telefone"),
    "categorias": ("nome",),
    "produtos": ("nome", "sku", "categoria_id", "preco_venda", "estoque_minimo"),
    "servicos": ("nome", "descricao", "preco"),
}

_CAMPOS_BUSCA = {
    "clientes": ("nome", "documento", "email", "telefone"),
    "fornecedores": ("nome", "documento", "email", "telefone"),
    "categorias": ("nome",),
    "produtos": ("nome", "sku"),
    "servicos": ("nome", "descricao"),
}


class CategoriaIndisponivel(RuntimeError):
    """A categoria não está disponível para um novo vínculo."""


def _exigir_categoria_ativa(conexao, categoria_id: int) -> None:
    categoria = conexao.execute(
        "SELECT ativo FROM rauvotech.categorias WHERE id = %s FOR SHARE",
        (categoria_id,),
    ).fetchone()
    if categoria is None or not categoria[0]:
        raise CategoriaIndisponivel


def listar(entidade: str, busca: str, ativo: bool | None, limite: int, deslocamento: int):
    tabela = sql.Identifier("rauvotech", entidade)
    colunas = sql.SQL(", ").join(map(sql.Identifier, (
        "id", *CAMPOS[entidade], "ativo", "criado_em", "atualizado_em",
    )))
    consulta = sql.SQL("SELECT {} FROM {}").format(colunas, tabela)
    filtros = []
    parametros = []
    if ativo is not None:
        filtros.append(sql.SQL("ativo = %s"))
        parametros.append(ativo)
    if busca:
        campos = sql.SQL(", ").join(map(sql.Identifier, _CAMPOS_BUSCA[entidade]))
        filtros.append(sql.SQL("strpos(lower(concat_ws(' ', {})), lower(%s)) > 0").format(campos))
        parametros.append(busca)
    if filtros:
        consulta += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(filtros)
    consulta += sql.SQL(" ORDER BY lower(nome), id LIMIT %s OFFSET %s")
    with transaction() as conexao:
        with conexao.cursor(row_factory=dict_row) as cursor:
            cursor.execute(consulta, (*parametros, limite, deslocamento))
            return cursor.fetchall()


def listar_categorias():
    with transaction() as conexao:
        with conexao.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT id, nome, ativo FROM rauvotech.categorias ORDER BY lower(nome), id"
            )
            return cursor.fetchall()


def inserir(entidade: str, dados: dict) -> int:
    campos = CAMPOS[entidade]
    consulta = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING id").format(
        sql.Identifier("rauvotech", entidade),
        sql.SQL(", ").join(map(sql.Identifier, campos)),
        sql.SQL(", ").join(sql.Placeholder() for _ in campos),
    )
    with transaction() as conexao:
        if entidade == "produtos":
            _exigir_categoria_ativa(conexao, dados["categoria_id"])
        return conexao.execute(consulta, tuple(dados[campo] for campo in campos)).fetchone()[0]


def atualizar(entidade: str, registro_id: int, versao: datetime, dados: dict) -> bool:
    campos_permitidos = (*CAMPOS[entidade], "ativo")
    campos = [campo for campo in campos_permitidos if campo in dados]
    atribuicoes = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(campo)) for campo in campos)
    consulta = sql.SQL(
        "UPDATE {} SET {}, atualizado_em = greatest(clock_timestamp(), atualizado_em + interval '1 microsecond') "
        "WHERE id = %s AND atualizado_em = %s RETURNING id"
    ).format(sql.Identifier("rauvotech", entidade), atribuicoes)
    parametros = (*(dados[campo] for campo in campos), registro_id, versao)
    with transaction() as conexao:
        if entidade == "produtos" and "categoria_id" in dados:
            atual = conexao.execute(
                "SELECT categoria_id FROM rauvotech.produtos WHERE id = %s AND atualizado_em = %s",
                (registro_id, versao),
            ).fetchone()
            if atual is None:
                return False
            if atual[0] != dados["categoria_id"]:
                _exigir_categoria_ativa(conexao, dados["categoria_id"])
        return conexao.execute(consulta, parametros).fetchone() is not None


def excluir(entidade: str, registro_id: int, versao: datetime) -> bool:
    if entidade not in CAMPOS:
        raise ValueError("Tipo de cadastro inválido.")
    consulta = sql.SQL("DELETE FROM {} WHERE id = %s AND atualizado_em = %s RETURNING id").format(
        sql.Identifier("rauvotech", entidade)
    )
    with transaction() as conexao:
        return conexao.execute(consulta, (registro_id, versao)).fetchone() is not None

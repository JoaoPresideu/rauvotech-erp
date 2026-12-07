"""Consultas e gravações do livro de movimentações de estoque."""

from psycopg.rows import dict_row

from database.connection import transaction


def listar_saldos(busca, criticos, ativos, limite, deslocamento):
    with transaction() as conexao, conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT p.id, p.nome, p.sku, p.ativo, c.nome AS categoria, p.estoque_minimo,
                   coalesce(m.saldo, 0) AS saldo
            FROM rauvotech.produtos p
            JOIN rauvotech.categorias c ON c.id = p.categoria_id
            LEFT JOIN LATERAL (
                SELECT sum(CASE WHEN tipo IN ('entrada', 'ajuste_entrada')
                                THEN quantidade ELSE -quantidade END) AS saldo
                FROM rauvotech.movimentacoes_estoque WHERE produto_id = p.id
            ) m ON true
            WHERE strpos(lower(concat_ws(' ', p.nome, p.sku, c.nome)), lower(%s)) > 0
              AND (NOT %s OR p.ativo)
              AND (NOT %s OR coalesce(m.saldo, 0) <= p.estoque_minimo)
            ORDER BY lower(p.nome), p.id LIMIT %s OFFSET %s
            """,
            (busca, ativos, criticos, limite, deslocamento),
        )
        return cursor.fetchall()


def listar_locais(produto_id):
    with transaction() as conexao, conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT localizacao, sum(CASE WHEN tipo IN ('entrada', 'ajuste_entrada')
                                         THEN quantidade ELSE -quantidade END) AS saldo
            FROM rauvotech.movimentacoes_estoque WHERE produto_id = %s
            GROUP BY localizacao ORDER BY localizacao
            """,
            (produto_id,),
        )
        return cursor.fetchall()


def listar_locais_em_lote(produto_ids):
    with transaction() as conexao, conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT produto_id, localizacao, sum(CASE WHEN tipo IN ('entrada', 'ajuste_entrada')
                                                     THEN quantidade ELSE -quantidade END) AS saldo
            FROM rauvotech.movimentacoes_estoque
            WHERE produto_id = ANY(%s::bigint[])
            GROUP BY produto_id, localizacao ORDER BY produto_id, localizacao
            """,
            (produto_ids,),
        )
        return cursor.fetchall()


def listar_historico(produto_id, limite, deslocamento):
    with transaction() as conexao, conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT m.id, m.produto_id, p.nome, p.sku, m.localizacao, m.tipo, m.quantidade,
                   m.quantidade_contada, m.motivo, m.usuario_id, u.nome AS responsavel,
                   m.ocorrida_em, m.registrada_em, m.estorno_de_id,
                   m.item_compra_id, m.item_venda_id, m.item_ordem_servico_id,
                   EXISTS (SELECT 1 FROM rauvotech.movimentacoes_estoque e
                           WHERE e.estorno_de_id = m.id) AS estornada
            FROM rauvotech.movimentacoes_estoque m
            JOIN rauvotech.produtos p ON p.id = m.produto_id
            JOIN rauvotech.usuarios u ON u.id = m.usuario_id
            WHERE (%s::bigint IS NULL OR m.produto_id = %s)
            ORDER BY m.ocorrida_em DESC, m.id DESC LIMIT %s OFFSET %s
            """,
            (produto_id, produto_id, limite, deslocamento),
        )
        return cursor.fetchall()


def bloquear_produtos(conexao, produto_ids):
    with conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT id, ativo FROM rauvotech.produtos
            WHERE id = ANY(%s::bigint[]) ORDER BY id FOR NO KEY UPDATE
            """,
            (produto_ids,),
        )
        return {item["id"]: item["ativo"] for item in cursor.fetchall()}


def consultar_posicao(conexao, produto_id, localizacao):
    return conexao.execute(
        """
        SELECT coalesce(sum(CASE WHEN tipo IN ('entrada', 'ajuste_entrada')
                                 THEN quantidade ELSE -quantidade END), 0),
               count(*)
        FROM rauvotech.movimentacoes_estoque WHERE produto_id = %s AND localizacao = %s
        """,
        (produto_id, localizacao),
    ).fetchone()


def buscar_movimento(conexao, movimento_id):
    with conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT id, produto_id, localizacao, tipo, quantidade, estorno_de_id,
                   EXISTS (SELECT 1 FROM rauvotech.movimentacoes_estoque e
                           WHERE e.estorno_de_id = m.id) AS estornada
            FROM rauvotech.movimentacoes_estoque m WHERE id = %s
            """,
            (movimento_id,),
        )
        return cursor.fetchone()


def inserir(conexao, produto_id, usuario_id, localizacao, tipo, quantidade, *, motivo=None,
            quantidade_contada=None, item_compra_id=None, item_venda_id=None,
            item_ordem_servico_id=None, estorno_de_id=None):
    return conexao.execute(
        """
        INSERT INTO rauvotech.movimentacoes_estoque
            (produto_id, usuario_id, localizacao, tipo, quantidade, motivo, quantidade_contada,
             item_compra_id, item_venda_id, item_ordem_servico_id, estorno_de_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """,
        (produto_id, usuario_id, localizacao, tipo, quantidade, motivo, quantidade_contada,
         item_compra_id, item_venda_id, item_ordem_servico_id, estorno_de_id),
    ).fetchone()[0]

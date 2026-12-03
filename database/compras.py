"""Persistência de Compras na transação do chamador."""

from psycopg.rows import dict_row


def _linhas(conexao, consulta, parametros):
    with conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(consulta, parametros)
        return cursor.fetchall()


def listar(conexao, busca, situacao, inicio, fim, limite, deslocamento):
    return _linhas(conexao, """
        SELECT c.id, f.nome AS fornecedor, u.nome AS responsavel, c.referencia_documento,
               c.situacao, c.criada_em, c.recebida_em, c.cancelada_em,
               (SELECT sum(i.total) FROM rauvotech.itens_compra i WHERE i.compra_id = c.id) AS total
        FROM rauvotech.compras c
        JOIN rauvotech.fornecedores f ON f.id = c.fornecedor_id
        JOIN rauvotech.usuarios u ON u.id = c.usuario_id
        WHERE (%s::text IS NULL OR c.situacao = %s)
          AND (%s::timestamptz IS NULL OR c.criada_em >= %s)
          AND (%s::timestamptz IS NULL OR c.criada_em < %s)
          AND strpos(lower(concat_ws(' ', c.id, f.nome, c.referencia_documento)), lower(%s)) > 0
        ORDER BY c.id DESC LIMIT %s OFFSET %s
        """, (situacao, situacao, inicio, inicio, fim, fim, busca, limite, deslocamento))


def cabecalho(conexao, compra_id):
    # A leitura também funciona em instalações anteriores à migração de auditoria.
    linhas = _linhas(conexao, """
        SELECT c.*, f.nome AS fornecedor, f.ativo AS fornecedor_ativo, u.nome AS responsavel,
               auditor.nome AS responsavel_cancelamento
        FROM rauvotech.compras c
        JOIN rauvotech.fornecedores f ON f.id = c.fornecedor_id
        JOIN rauvotech.usuarios u ON u.id = c.usuario_id
        LEFT JOIN rauvotech.usuarios auditor ON auditor.id = (to_jsonb(c)->>'cancelada_por')::bigint
        WHERE c.id = %s
        """, (compra_id,))
    return linhas[0] if linhas else None


def bloquear_compra(conexao, compra_id):
    return conexao.execute(
        "SELECT situacao FROM rauvotech.compras WHERE id = %s FOR UPDATE", (compra_id,),
    ).fetchone()


def itens(conexao, compra_id):
    return _linhas(conexao, """
        SELECT i.*, p.nome AS produto, p.sku, p.ativo AS produto_ativo
        FROM rauvotech.itens_compra i
        JOIN rauvotech.produtos p ON p.id = i.produto_id
        WHERE i.compra_id = %s ORDER BY i.id
        """, (compra_id,))


def movimentos(conexao, compra_id):
    return _linhas(conexao, """
        SELECT m.id, m.item_compra_id, m.tipo, m.produto_id, m.quantidade, m.localizacao,
               m.estorno_de_id, m.ocorrida_em, m.registrada_em, m.motivo, u.nome AS responsavel,
               m.usuario_id, m.item_venda_id, m.item_ordem_servico_id
        FROM rauvotech.itens_compra i
        JOIN rauvotech.movimentacoes_estoque original ON original.item_compra_id = i.id
        JOIN rauvotech.movimentacoes_estoque m ON m.id = original.id OR m.estorno_de_id = original.id
        JOIN rauvotech.usuarios u ON u.id = m.usuario_id
        WHERE i.compra_id = %s ORDER BY m.id
        """, (compra_id,))


def titulos(conexao, compra_id):
    return _linhas(conexao, """
        SELECT l.id, l.descricao, l.valor, l.competencia_em, l.vencimento_em, l.criado_em,
               l.cancelado_em, l.motivo_cancelamento, u.nome AS responsavel,
               auditor.nome AS responsavel_cancelamento,
               COALESCE((SELECT sum(CASE WHEN m.natureza = 'liquidacao' THEN m.valor ELSE -m.valor END)
                         FROM rauvotech.movimentacoes_financeiras m
                         WHERE m.lancamento_id = l.id), 0) AS liquidado
        FROM rauvotech.lancamentos_financeiros l
        JOIN rauvotech.usuarios u ON u.id = l.usuario_id
        LEFT JOIN rauvotech.usuarios auditor ON auditor.id = l.cancelado_por
        WHERE l.compra_id = %s ORDER BY l.id
        """, (compra_id,))


def fornecedor_ativo(conexao, fornecedor_id):
    linha = conexao.execute(
        "SELECT ativo FROM rauvotech.fornecedores WHERE id = %s FOR SHARE", (fornecedor_id,),
    ).fetchone()
    return linha is not None and linha[0]


def inserir(conexao, fornecedor_id, usuario_id, referencia, itens_compra):
    compra_id = conexao.execute("""
        INSERT INTO rauvotech.compras (fornecedor_id, usuario_id, referencia_documento)
        VALUES (%s, %s, %s) RETURNING id
        """, (fornecedor_id, usuario_id, referencia)).fetchone()[0]
    with conexao.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO rauvotech.itens_compra (compra_id, produto_id, quantidade, custo_unitario, desconto)
            VALUES (%s, %s, %s, %s, %s)
            """, [(compra_id, item.produto_id, item.quantidade, item.custo_unitario, item.desconto)
                  for item in itens_compra])
    return compra_id


def inserir_titulo(conexao, compra_id, usuario_id, valor, vencimento):
    conexao.execute("""
        INSERT INTO rauvotech.lancamentos_financeiros
            (compra_id, usuario_id, tipo, descricao, valor, competencia_em, vencimento_em)
        VALUES (%s, %s, 'a_pagar', %s, %s, clock_timestamp(), %s)
        """, (compra_id, usuario_id, f"Recebimento da compra #{compra_id}", valor, vencimento))


def atualizar_recebimento(conexao, compra_id, completa):
    conexao.execute("""
        UPDATE rauvotech.compras
        SET situacao = %s, recebida_em = CASE WHEN %s THEN greatest(clock_timestamp(), criada_em) END
        WHERE id = %s
        """, ("recebida" if completa else "recebida_parcialmente", completa, compra_id))


def bloquear_titulos(conexao, compra_id):
    conexao.execute("""
        SELECT id FROM rauvotech.lancamentos_financeiros
        WHERE compra_id = %s ORDER BY id FOR UPDATE
        """, (compra_id,)).fetchall()


def cancelar(conexao, compra_id, usuario_id, motivo):
    conexao.execute("""
        UPDATE rauvotech.lancamentos_financeiros
        SET cancelado_em = greatest(clock_timestamp(), criado_em), cancelado_por = %s, motivo_cancelamento = %s
        WHERE compra_id = %s AND cancelado_em IS NULL
        """, (usuario_id, motivo, compra_id))
    conexao.execute("""
        UPDATE rauvotech.compras
        SET situacao = 'cancelada', cancelada_em = greatest(clock_timestamp(), recebida_em, criada_em),
            cancelada_por = %s, motivo_cancelamento = %s
        WHERE id = %s
        """, (usuario_id, motivo, compra_id))

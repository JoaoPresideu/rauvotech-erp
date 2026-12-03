"""Persistência de Vendas na conexão transacional do chamador."""

from psycopg.rows import dict_row


def _linhas(conexao, consulta, parametros):
    with conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(consulta, parametros)
        return cursor.fetchall()


def listar(conexao, busca, situacao, inicio, fim, limite, deslocamento):
    return _linhas(conexao, """
        SELECT v.id, c.nome AS cliente, u.nome AS responsavel, v.situacao, v.criada_em,
               v.pedido_em, v.faturada_em, v.cancelada_em, v.referencia_faturamento,
               (SELECT sum(i.total) FROM rauvotech.itens_venda i WHERE i.venda_id = v.id) AS total
        FROM rauvotech.vendas v
        LEFT JOIN rauvotech.clientes c ON c.id = v.cliente_id
        JOIN rauvotech.usuarios u ON u.id = v.usuario_id
        WHERE (%s::text IS NULL OR v.situacao = %s)
          AND (%s::timestamptz IS NULL OR v.criada_em >= %s)
          AND (%s::timestamptz IS NULL OR v.criada_em < %s)
          AND strpos(lower(concat_ws(' ', v.id, c.nome, v.referencia_faturamento)), lower(%s)) > 0
        ORDER BY v.id DESC LIMIT %s OFFSET %s
        """, (situacao, situacao, inicio, inicio, fim, fim, busca, limite, deslocamento))


def cabecalho(conexao, venda_id):
    # A leitura também inclui documentos gravados antes da migração de auditoria.
    linhas = _linhas(conexao, """
        SELECT v.*, c.nome AS cliente, c.ativo AS cliente_ativo, u.nome AS responsavel,
               auditor.nome AS responsavel_cancelamento
        FROM rauvotech.vendas v
        LEFT JOIN rauvotech.clientes c ON c.id = v.cliente_id
        JOIN rauvotech.usuarios u ON u.id = v.usuario_id
        LEFT JOIN rauvotech.usuarios auditor ON auditor.id = (to_jsonb(v)->>'cancelada_por')::bigint
        WHERE v.id = %s
        """, (venda_id,))
    return linhas[0] if linhas else None


def itens(conexao, venda_id):
    return _linhas(conexao, """
        SELECT i.*, p.nome AS produto, p.sku, p.ativo AS produto_ativo
        FROM rauvotech.itens_venda i JOIN rauvotech.produtos p ON p.id = i.produto_id
        WHERE i.venda_id = %s ORDER BY i.id
        """, (venda_id,))


def movimentos(conexao, venda_id):
    return _linhas(conexao, """
        SELECT m.id, m.item_venda_id, m.item_compra_id, m.item_ordem_servico_id, m.tipo,
               m.produto_id, m.quantidade, m.localizacao, m.estorno_de_id, m.usuario_id,
               m.ocorrida_em, m.registrada_em, m.motivo, u.nome AS responsavel
        FROM rauvotech.itens_venda i
        JOIN rauvotech.movimentacoes_estoque original ON original.item_venda_id = i.id
        JOIN rauvotech.movimentacoes_estoque m ON m.id = original.id OR m.estorno_de_id = original.id
        JOIN rauvotech.usuarios u ON u.id = m.usuario_id
        WHERE i.venda_id = %s ORDER BY m.id
        """, (venda_id,))


def titulos(conexao, venda_id):
    return _linhas(conexao, """
        SELECT l.id, l.descricao, l.valor, l.competencia_em, l.vencimento_em, l.criado_em,
               l.cancelado_em, l.motivo_cancelamento, u.nome AS responsavel,
               auditor.nome AS responsavel_cancelamento,
               COALESCE((SELECT sum(CASE WHEN m.natureza = 'liquidacao' THEN m.valor ELSE -m.valor END)
                         FROM rauvotech.movimentacoes_financeiras m WHERE m.lancamento_id = l.id), 0) AS liquidado
        FROM rauvotech.lancamentos_financeiros l
        JOIN rauvotech.usuarios u ON u.id = l.usuario_id
        LEFT JOIN rauvotech.usuarios auditor ON auditor.id = l.cancelado_por
        WHERE l.venda_id = %s ORDER BY l.id
        """, (venda_id,))


def cliente_ativo(conexao, cliente_id):
    linha = conexao.execute(
        "SELECT ativo FROM rauvotech.clientes WHERE id = %s FOR SHARE", (cliente_id,),
    ).fetchone()
    return linha is not None and linha[0]


def ultima_aquisicao(conexao, produto_id):
    return conexao.execute("""
        SELECT i.total, i.quantidade
        FROM rauvotech.movimentacoes_estoque m
        JOIN rauvotech.itens_compra i ON i.id = m.item_compra_id AND i.produto_id = m.produto_id
        JOIN rauvotech.compras c ON c.id = i.compra_id
        WHERE m.produto_id = %s AND m.tipo = 'entrada'
          AND c.situacao IN ('recebida_parcialmente', 'recebida')
          AND NOT EXISTS (SELECT 1 FROM rauvotech.movimentacoes_estoque e WHERE e.estorno_de_id = m.id)
        ORDER BY m.ocorrida_em DESC, m.id DESC LIMIT 1
        """, (produto_id,)).fetchone()


def inserir(conexao, cliente_id, usuario_id, itens_venda):
    venda_id = conexao.execute("""
        INSERT INTO rauvotech.vendas (cliente_id, usuario_id) VALUES (%s, %s) RETURNING id
        """, (cliente_id, usuario_id)).fetchone()[0]
    with conexao.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO rauvotech.itens_venda
                (venda_id, produto_id, quantidade, preco_unitario, custo_unitario, desconto)
            VALUES (%s, %s, %s, %s, %s, %s)
            """, [(venda_id, item.produto_id, item.quantidade, item.preco_unitario, item.custo_unitario,
                   item.desconto) for item in itens_venda])
    return venda_id


def bloquear_venda(conexao, venda_id):
    return conexao.execute(
        "SELECT situacao, pedido_em FROM rauvotech.vendas WHERE id = %s FOR UPDATE", (venda_id,),
    ).fetchone()


def confirmar_pedido(conexao, venda_id):
    conexao.execute("""
        UPDATE rauvotech.vendas SET situacao = 'pedido', pedido_em = greatest(clock_timestamp(), criada_em)
        WHERE id = %s
        """, (venda_id,))


def faturar(conexao, venda_id, referencia):
    conexao.execute("""
        UPDATE rauvotech.vendas
        SET situacao = 'faturada', faturada_em = greatest(clock_timestamp(), pedido_em), referencia_faturamento = %s
        WHERE id = %s
        """, (referencia, venda_id))


def inserir_titulo(conexao, venda_id, usuario_id, valor, vencimento):
    conexao.execute("""
        INSERT INTO rauvotech.lancamentos_financeiros
            (venda_id, usuario_id, tipo, descricao, valor, competencia_em, vencimento_em)
        VALUES (%s, %s, 'a_receber', %s, %s, clock_timestamp(), %s)
        """, (venda_id, usuario_id, f"Faturamento da venda #{venda_id}", valor, vencimento))


def bloquear_titulos(conexao, venda_id):
    conexao.execute("""
        SELECT id FROM rauvotech.lancamentos_financeiros
        WHERE venda_id = %s ORDER BY id FOR UPDATE
        """, (venda_id,)).fetchall()


def cancelar_titulos(conexao, venda_id, usuario_id, motivo):
    conexao.execute("""
        UPDATE rauvotech.lancamentos_financeiros
        SET cancelado_em = greatest(clock_timestamp(), criado_em), cancelado_por = %s, motivo_cancelamento = %s
        WHERE venda_id = %s AND cancelado_em IS NULL
        """, (usuario_id, motivo, venda_id))


def cancelar(conexao, venda_id, usuario_id, motivo):
    conexao.execute("""
        UPDATE rauvotech.vendas
        SET situacao = 'cancelada', cancelada_em = greatest(clock_timestamp(), faturada_em, pedido_em, criada_em),
            cancelada_por = %s, motivo_cancelamento = %s
        WHERE id = %s
        """, (usuario_id, motivo, venda_id))

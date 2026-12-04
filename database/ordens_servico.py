"""Persistência de ordens de serviço na transação do chamador."""

from psycopg.rows import dict_row


def _linhas(conexao, consulta, parametros):
    with conexao.cursor(row_factory=dict_row) as cursor:
        cursor.execute(consulta, parametros)
        return cursor.fetchall()


def listar(conexao, busca, situacao, inicio, fim, limite, deslocamento):
    return _linhas(conexao, """
        SELECT o.id, c.nome AS cliente, o.equipamento, o.numero_serie, o.situacao, o.aberta_em,
               coalesce((SELECT sum(i.total) FROM rauvotech.itens_ordem_servico i
                         WHERE i.ordem_servico_id = o.id), 0) AS total
        FROM rauvotech.ordens_servico o JOIN rauvotech.clientes c ON c.id = o.cliente_id
        WHERE (%s::text IS NULL OR o.situacao = %s)
          AND (%s::timestamptz IS NULL OR o.aberta_em >= %s)
          AND (%s::timestamptz IS NULL OR o.aberta_em < %s)
          AND strpos(lower(concat_ws(' ', o.id, c.nome, o.equipamento, o.numero_serie)), lower(%s)) > 0
        ORDER BY o.id DESC LIMIT %s OFFSET %s
        """, (situacao, situacao, inicio, inicio, fim, fim, busca, limite, deslocamento))


def cabecalho(conexao, ordem_id):
    linhas = _linhas(conexao, """
        SELECT o.*, c.nome AS cliente, u.nome AS responsavel, t.nome AS tecnico,
               a.nome AS responsavel_cancelamento
        FROM rauvotech.ordens_servico o
        JOIN rauvotech.clientes c ON c.id = o.cliente_id
        JOIN rauvotech.usuarios u ON u.id = o.usuario_id
        LEFT JOIN rauvotech.usuarios t ON t.id = o.tecnico_id
        LEFT JOIN rauvotech.usuarios a ON a.id = o.cancelada_por
        WHERE o.id = %s
        """, (ordem_id,))
    return linhas[0] if linhas else None


def itens(conexao, ordem_id):
    return _linhas(conexao, """
        SELECT i.*, coalesce(p.nome, s.nome) AS nome
        FROM rauvotech.itens_ordem_servico i
        LEFT JOIN rauvotech.produtos p ON p.id = i.produto_id
        LEFT JOIN rauvotech.servicos s ON s.id = i.servico_id
        WHERE i.ordem_servico_id = %s ORDER BY i.id
        """, (ordem_id,))


def historico(conexao, ordem_id):
    return _linhas(conexao, """
        SELECT h.*, u.nome AS responsavel
        FROM rauvotech.historico_ordens_servico h
        JOIN rauvotech.usuarios u ON u.id = h.usuario_id
        WHERE h.ordem_servico_id = %s ORDER BY h.ocorrida_em, h.id
        """, (ordem_id,))


def movimentos(conexao, ordem_id):
    return _linhas(conexao, """
        SELECT m.*, u.nome AS responsavel
        FROM rauvotech.itens_ordem_servico i
        JOIN rauvotech.movimentacoes_estoque original ON original.item_ordem_servico_id = i.id
        JOIN rauvotech.movimentacoes_estoque m ON m.id = original.id OR m.estorno_de_id = original.id
        JOIN rauvotech.usuarios u ON u.id = m.usuario_id
        WHERE i.ordem_servico_id = %s ORDER BY m.id
        """, (ordem_id,))


def titulos(conexao, ordem_id):
    return _linhas(conexao, """
        SELECT l.*, u.nome AS responsavel, a.nome AS responsavel_cancelamento,
               coalesce((SELECT sum(CASE WHEN m.natureza = 'liquidacao' THEN m.valor ELSE -m.valor END)
                         FROM rauvotech.movimentacoes_financeiras m WHERE m.lancamento_id = l.id), 0) AS liquidado
        FROM rauvotech.lancamentos_financeiros l
        JOIN rauvotech.usuarios u ON u.id = l.usuario_id
        LEFT JOIN rauvotech.usuarios a ON a.id = l.cancelado_por
        WHERE l.ordem_servico_id = %s ORDER BY l.id
        """, (ordem_id,))


def listar_tecnicos(conexao, busca):
    return _linhas(conexao, """
        SELECT id, nome FROM rauvotech.usuarios
        WHERE ativo AND strpos(lower(concat_ws(' ', nome, id)), lower(%s)) > 0
        ORDER BY lower(nome), id LIMIT 51
        """, (busca,))


def tecnico_ativo(conexao, tecnico_id):
    linha = conexao.execute(
        "SELECT ativo FROM rauvotech.usuarios WHERE id = %s FOR SHARE", (tecnico_id,),
    ).fetchone()
    return linha is not None and linha[0]


def servicos_ativos(conexao, servico_ids):
    ids = sorted(set(servico_ids))
    if not ids:
        return True
    linhas = conexao.execute("""
        SELECT ativo FROM rauvotech.servicos WHERE id = ANY(%s)
        ORDER BY id FOR SHARE
        """, (ids,)).fetchall()
    return len(linhas) == len(ids) and all(ativo for (ativo,) in linhas)


def inserir(conexao, cliente_id, usuario_id, tecnico_id, equipamento, numero_serie, problema):
    return conexao.execute("""
        INSERT INTO rauvotech.ordens_servico
            (cliente_id, usuario_id, tecnico_id, equipamento, numero_serie, problema)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, aberta_em
        """, (cliente_id, usuario_id, tecnico_id, equipamento, numero_serie, problema)).fetchone()


def bloquear(conexao, ordem_id):
    linhas = _linhas(conexao, """
        SELECT * FROM rauvotech.ordens_servico WHERE id = %s FOR UPDATE
        """, (ordem_id,))
    return linhas[0] if linhas else None


def diagnosticar(conexao, ordem_id, tecnico_id, diagnostico):
    conexao.execute("""
        UPDATE rauvotech.ordens_servico
        SET tecnico_id = %s, diagnostico = %s, revisao = revisao + 1 WHERE id = %s
        """, (tecnico_id, diagnostico, ordem_id))


def inserir_itens(conexao, ordem_id, itens_os):
    with conexao.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO rauvotech.itens_ordem_servico
                (ordem_servico_id, produto_id, servico_id, quantidade, preco_unitario, custo_unitario, desconto)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, [(ordem_id, item.produto_id, item.servico_id, item.quantidade, item.preco_unitario,
                   item.custo_unitario, item.desconto) for item in itens_os])


def registrar_evento(conexao, ordem_id, usuario_id, anterior, nova, quando, observacao=None):
    conexao.execute("""
        INSERT INTO rauvotech.historico_ordens_servico
            (ordem_servico_id, usuario_id, situacao_anterior, situacao_nova, ocorrida_em, observacao)
        VALUES (%s, %s, %s, %s, %s, %s)
        """, (ordem_id, usuario_id, anterior, nova, quando, observacao))


def transicionar(conexao, ordem_id, usuario_id, anterior, nova, observacao=None):
    quando = conexao.execute("""
        SELECT greatest(clock_timestamp(), aberta_em, concluida_em,
                        (SELECT max(ocorrida_em) FROM rauvotech.historico_ordens_servico
                         WHERE ordem_servico_id = o.id))
        FROM rauvotech.ordens_servico o WHERE id = %s
        """, (ordem_id,)).fetchone()[0]
    conexao.execute("""
        UPDATE rauvotech.ordens_servico SET situacao = %(nova)s, revisao = revisao + 1,
            concluida_em = CASE WHEN %(nova)s = 'concluida' THEN %(quando)s ELSE concluida_em END,
            entregue_em = CASE WHEN %(nova)s = 'entregue' THEN %(quando)s ELSE entregue_em END,
            cancelada_em = CASE WHEN %(nova)s = 'cancelada' THEN %(quando)s ELSE cancelada_em END,
            cancelada_por = CASE WHEN %(nova)s = 'cancelada' THEN %(usuario)s ELSE cancelada_por END,
            motivo_cancelamento = CASE WHEN %(nova)s = 'cancelada' THEN %(observacao)s ELSE motivo_cancelamento END
        WHERE id = %(id)s
        """, dict(nova=nova, quando=quando, usuario=usuario_id, observacao=observacao, id=ordem_id))
    registrar_evento(conexao, ordem_id, usuario_id, anterior, nova, quando, observacao)


def inserir_titulo(conexao, ordem_id, usuario_id, valor, vencimento):
    conexao.execute("""
        INSERT INTO rauvotech.lancamentos_financeiros
            (ordem_servico_id, usuario_id, tipo, descricao, valor, competencia_em, vencimento_em)
        VALUES (%s, %s, 'a_receber', %s, %s, clock_timestamp(), %s)
        """, (ordem_id, usuario_id, f"Conclusão da OS #{ordem_id}", valor, vencimento))


def bloquear_titulos(conexao, ordem_id):
    conexao.execute("""
        SELECT id FROM rauvotech.lancamentos_financeiros
        WHERE ordem_servico_id = %s ORDER BY id FOR UPDATE
        """, (ordem_id,)).fetchall()


def cancelar_titulos(conexao, ordem_id, usuario_id, motivo):
    conexao.execute("""
        UPDATE rauvotech.lancamentos_financeiros
        SET cancelado_em = greatest(clock_timestamp(), criado_em), cancelado_por = %s, motivo_cancelamento = %s
        WHERE ordem_servico_id = %s AND cancelado_em IS NULL
        """, (usuario_id, motivo, ordem_id))

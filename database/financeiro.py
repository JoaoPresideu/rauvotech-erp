"""Consultas e gravações financeiras na transação do chamador."""

from psycopg.rows import dict_row


def _linhas(conexao, consulta, parametros):
    with conexao.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(consulta, parametros).fetchall()


ORIGEM = """
    SELECT l.*, CASE WHEN l.compra_id IS NOT NULL THEN 'compra'
                     WHEN l.venda_id IS NOT NULL THEN 'venda'
                     WHEN l.ordem_servico_id IS NOT NULL THEN 'ordem_servico'
                     ELSE 'avulso' END AS origem,
           COALESCE(l.compra_id, l.venda_id, l.ordem_servico_id) AS documento_id,
           COALESCE(c.referencia_documento, v.referencia_faturamento) AS referencia,
           COALESCE(cl.nome, f.nome) AS contraparte,
           u.nome AS responsavel, auditor.nome AS responsavel_cancelamento
    FROM rauvotech.lancamentos_financeiros l
    LEFT JOIN rauvotech.compras c ON c.id = l.compra_id
    LEFT JOIN rauvotech.vendas v ON v.id = l.venda_id
    LEFT JOIN rauvotech.ordens_servico os ON os.id = l.ordem_servico_id
    LEFT JOIN rauvotech.clientes cl ON cl.id = COALESCE(v.cliente_id, os.cliente_id, l.cliente_id)
    LEFT JOIN rauvotech.fornecedores f ON f.id = COALESCE(c.fornecedor_id, l.fornecedor_id)
    JOIN rauvotech.usuarios u ON u.id = l.usuario_id
    LEFT JOIN rauvotech.usuarios auditor ON auditor.id = l.cancelado_por
"""

HISTORICO = """
    SELECT COALESCE(max(id), 0) AS revisao, COALESCE(sum(efeito), 0) AS liquidado,
           (COALESCE(bool_or(invalido OR acumulado < 0 OR acumulado > l.valor), false)
            OR (l.cancelado_em IS NOT NULL AND COALESCE(sum(efeito), 0) <> 0)) AS invalido
    FROM (
        SELECT m.id, delta.efeito, sum(delta.efeito) OVER (ORDER BY m.id) AS acumulado,
               (m.ocorrida_em < l.criado_em
                OR (l.cancelado_em IS NOT NULL AND m.ocorrida_em > l.cancelado_em)
                OR (m.natureza = 'estorno' AND
                    (o.id >= m.id OR o.meio <> m.meio OR o.ocorrida_em > m.ocorrida_em))) AS invalido
        FROM rauvotech.movimentacoes_financeiras m
        LEFT JOIN rauvotech.movimentacoes_financeiras o ON o.id = m.estorno_de_id
        CROSS JOIN LATERAL (
            SELECT CASE WHEN m.natureza = 'liquidacao' THEN m.valor ELSE -m.valor END AS efeito
        ) delta
        WHERE m.lancamento_id = l.id
    ) movimentos
"""

SALDOS = f"""
    SELECT l.*, h.revisao, h.liquidado,
           CASE WHEN h.invalido THEN 'inconsistente'
                WHEN l.cancelado_em IS NOT NULL THEN 'cancelado'
                WHEN h.liquidado = 0 THEN 'aberto'
                WHEN h.liquidado = l.valor THEN 'liquidado'
                ELSE 'parcial' END AS situacao,
           CASE WHEN l.cancelado_em IS NULL THEN l.valor - h.liquidado ELSE 0 END AS pendente
    FROM origem l CROSS JOIN LATERAL ({HISTORICO}) h
"""


def listar(conexao, filtros, limite, deslocamento):
    return _linhas(conexao, f"""
        WITH origem AS ({ORIGEM}), saldos AS ({SALDOS})
        SELECT * FROM saldos
        WHERE (%(id)s::bigint IS NULL OR id = %(id)s)
          AND strpos(lower(descricao), lower(%(descricao)s)) > 0
          AND strpos(lower(COALESCE(contraparte, '')), lower(%(contraparte)s)) > 0
          AND (%(tipo)s::text IS NULL OR tipo = %(tipo)s)
          AND (%(origem)s::text IS NULL OR origem = %(origem)s)
          AND (%(situacao)s::text IS NULL OR situacao = %(situacao)s)
          AND (%(cancelados)s OR cancelado_em IS NULL)
          AND (%(competencia_inicio)s::timestamptz IS NULL OR competencia_em >= %(competencia_inicio)s)
          AND (%(competencia_fim)s::timestamptz IS NULL OR competencia_em < %(competencia_fim)s)
          AND (%(vencimento_inicio)s::timestamptz IS NULL OR vencimento_em >= %(vencimento_inicio)s)
          AND (%(vencimento_fim)s::timestamptz IS NULL OR vencimento_em < %(vencimento_fim)s)
          AND (NOT %(vencidos)s OR (situacao <> 'inconsistente' AND pendente > 0 AND vencimento_em < %(hoje)s))
        ORDER BY vencimento_em, id LIMIT %(limite)s OFFSET %(deslocamento)s
        """, dict(filtros, limite=limite, deslocamento=deslocamento))


def consultar(conexao, titulo_id):
    linhas = _linhas(conexao, f"""
        WITH origem AS ({ORIGEM} WHERE l.id = %s)
        {SALDOS}
        """, (titulo_id,))
    return linhas[0] if linhas else None


def bloquear(conexao, titulo_id):
    return conexao.execute("""
        SELECT id FROM rauvotech.lancamentos_financeiros WHERE id = %s FOR UPDATE
        """, (titulo_id,)).fetchone() is not None


def inserir_titulo(conexao, usuario_id, tipo, descricao, valor, competencia, vencimento, cliente, fornecedor):
    return conexao.execute("""
        INSERT INTO rauvotech.lancamentos_financeiros
            (usuario_id, tipo, descricao, valor, competencia_em, vencimento_em, cliente_id, fornecedor_id,
             criado_em)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp()) RETURNING id
        """, (usuario_id, tipo, descricao, valor, competencia, vencimento, cliente, fornecedor)).fetchone()[0]


def cancelar(conexao, titulo_id, usuario_id, motivo):
    conexao.execute("""
        UPDATE rauvotech.lancamentos_financeiros
        SET cancelado_em = clock_timestamp(), cancelado_por = %s, motivo_cancelamento = %s
        WHERE id = %s
        """, (usuario_id, motivo, titulo_id))


def titulo_do_movimento(conexao, movimento_id):
    linha = conexao.execute("""
        SELECT lancamento_id FROM rauvotech.movimentacoes_financeiras WHERE id = %s
        """, (movimento_id,)).fetchone()
    return linha[0] if linha else None


def movimento(conexao, movimento_id):
    linhas = _linhas(conexao, """
        SELECT m.*, e.id AS estornado_por
        FROM rauvotech.movimentacoes_financeiras m
        LEFT JOIN rauvotech.movimentacoes_financeiras e ON e.estorno_de_id = m.id
        WHERE m.id = %s
        """, (movimento_id,))
    return linhas[0] if linhas else None


def inserir_movimento(conexao, titulo_id, usuario_id, natureza, valor, meio, motivo=None, original=None):
    return conexao.execute("""
        WITH instante AS MATERIALIZED (SELECT clock_timestamp() AS agora)
        INSERT INTO rauvotech.movimentacoes_financeiras
            (lancamento_id, usuario_id, natureza, valor, meio, motivo, estorno_de_id,
             ocorrida_em, registrada_em)
        SELECT %s, %s, %s, %s, %s, %s, %s, agora, agora FROM instante
        RETURNING id
        """, (titulo_id, usuario_id, natureza, valor, meio, motivo, original)).fetchone()[0]


EFEITO_CAIXA = """
    CASE WHEN (l.tipo = 'a_receber') = (m.natureza = 'liquidacao') THEN m.valor ELSE -m.valor END
"""


def listar_movimentos(conexao, filtros, limite, deslocamento):
    return _linhas(conexao, f"""
        WITH origem AS ({ORIGEM})
        SELECT m.*, l.origem, l.documento_id, l.referencia, l.descricao, l.tipo,
               u.nome AS responsavel, e.id AS estornado_por, {EFEITO_CAIXA} AS efeito_caixa
        FROM rauvotech.movimentacoes_financeiras m
        JOIN origem l ON l.id = m.lancamento_id
        JOIN rauvotech.usuarios u ON u.id = m.usuario_id
        LEFT JOIN rauvotech.movimentacoes_financeiras e ON e.estorno_de_id = m.id
        WHERE (%(id)s::bigint IS NULL OR l.id = %(id)s)
          AND (%(inicio)s::timestamptz IS NULL OR m.ocorrida_em >= %(inicio)s)
          AND (%(fim)s::timestamptz IS NULL OR m.ocorrida_em < %(fim)s)
          AND (%(tipo)s::text IS NULL OR l.tipo = %(tipo)s)
          AND (%(natureza)s::text IS NULL OR m.natureza = %(natureza)s)
          AND (%(meio)s::text IS NULL OR m.meio = %(meio)s)
          AND (%(origem)s::text IS NULL OR l.origem = %(origem)s)
          AND strpos(lower(concat_ws(' ', l.id, l.documento_id, l.referencia, l.descricao)), lower(%(busca)s)) > 0
        ORDER BY m.ocorrida_em DESC, m.id DESC LIMIT %(limite)s OFFSET %(deslocamento)s
        """, dict(filtros, limite=limite, deslocamento=deslocamento))


def posicao(conexao, hoje):
    return _linhas(conexao, f"""
        WITH origem AS (SELECT * FROM rauvotech.lancamentos_financeiros), saldos AS ({SALDOS})
        SELECT tipo, COALESCE(sum(pendente), 0) AS aberto,
               COALESCE(sum(pendente) FILTER (WHERE vencimento_em < %s), 0) AS vencido,
               count(*) FILTER (WHERE situacao = 'inconsistente') AS inconsistentes
        FROM saldos GROUP BY tipo
        """, (hoje,))


def competencia(conexao, inicio, fim):
    return _linhas(conexao, """
        SELECT tipo, sum(valor) AS bruto,
               COALESCE(sum(valor) FILTER (WHERE cancelado_em IS NOT NULL), 0) AS cancelado,
               COALESCE(sum(valor) FILTER (WHERE cancelado_em IS NULL), 0) AS liquido
        FROM rauvotech.lancamentos_financeiros
        WHERE competencia_em >= %s AND competencia_em < %s GROUP BY tipo
        """, (inicio, fim))


CAIXA = """
    COALESCE(sum(movimentos.valor) FILTER (WHERE tipo = 'a_receber' AND natureza = 'liquidacao'), 0)
        AS recebimentos_brutos,
    COALESCE(sum(movimentos.valor) FILTER (WHERE tipo = 'a_receber' AND natureza = 'estorno'), 0)
        AS estornos_recebimentos,
    COALESCE(sum(movimentos.valor) FILTER (WHERE tipo = 'a_pagar' AND natureza = 'liquidacao'), 0)
        AS pagamentos_brutos,
    COALESCE(sum(movimentos.valor) FILTER (WHERE tipo = 'a_pagar' AND natureza = 'estorno'), 0)
        AS estornos_pagamentos
"""


def fluxo(conexao, inicio, fim, *, com_diario=True):
    totais = _linhas(conexao, f"""
        WITH movimentos AS (
            SELECT m.valor, m.natureza, m.ocorrida_em, l.tipo, {EFEITO_CAIXA} AS efeito
            FROM rauvotech.movimentacoes_financeiras m
            JOIN rauvotech.lancamentos_financeiros l ON l.id = m.lancamento_id
            WHERE m.ocorrida_em < %(fim)s
        )
        SELECT (SELECT COALESCE(sum(efeito), 0) FROM movimentos WHERE ocorrida_em < %(inicio)s) AS anterior,
               {CAIXA}
        FROM movimentos WHERE ocorrida_em >= %(inicio)s
        """, {"inicio": inicio, "fim": fim})[0]
    if not com_diario:
        return totais, []

    dias = _linhas(conexao, f"""
        WITH movimentos AS (
            SELECT m.valor, m.natureza, m.ocorrida_em, l.tipo
            FROM rauvotech.movimentacoes_financeiras m
            JOIN rauvotech.lancamentos_financeiros l ON l.id = m.lancamento_id
            WHERE m.ocorrida_em >= %s AND m.ocorrida_em < %s
        )
        SELECT ((ocorrida_em AT TIME ZONE 'UTC') - interval '3 hours')::date AS dia, {CAIXA}
        FROM movimentos
        GROUP BY 1 ORDER BY 1
        """, (inicio, fim))
    return totais, dias

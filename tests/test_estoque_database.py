import unittest
from unittest.mock import MagicMock, patch

from database import estoque


class TestEstoqueDatabase(unittest.TestCase):
    def setUp(self):
        self.transacao = self.enterContext(patch.object(estoque, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value

    def test_saldos_incluem_zero_e_comparam_minimo_total(self):
        termo = "SKU'_%"
        estoque.listar_saldos(termo, True, False, 26, 50)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("p.nome, p.sku, c.nome", sql)
        self.assertIn("coalesce(m.saldo, 0) <= p.estoque_minimo", sql)
        self.assertIn("THEN quantidade ELSE -quantidade", sql)
        self.assertNotIn(termo, sql)
        self.assertEqual(params, (termo, False, True, 26, 50))

    def test_historico_inclui_origens_responsavel_e_produtos_inativos(self):
        estoque.listar_historico(8, 26, 0)
        sql, params = self.cursor.execute.call_args.args
        for campo in ("item_compra_id", "item_venda_id", "item_ordem_servico_id", "estorno_de_id",
                      "u.nome AS responsavel", "m.ocorrida_em", "m.registrada_em"):
            self.assertIn(campo, sql)
        self.assertNotIn("p.ativo", sql)
        self.assertEqual(params, (8, 8, 26, 0))

    def test_bloqueio_transacional_estavel_e_posicao_por_local(self):
        self.cursor.fetchall.return_value = [{"id": 4, "ativo": False}]
        self.assertEqual(estoque.bloquear_produtos(self.conexao, [4]), {4: False})
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("ORDER BY id FOR NO KEY UPDATE", sql)
        self.assertEqual(params, ([4],))
        estoque.consultar_posicao(self.conexao, 4, "A")
        sql, params = self.conexao.execute.call_args.args
        self.assertIn("count(*)", sql)
        self.assertIn("produto_id = %s AND localizacao = %s", sql)
        self.assertEqual(params, (4, "A"))

    def test_gravacao_e_apenas_insert_na_conexao_recebida(self):
        conexao = MagicMock()
        conexao.execute.return_value.fetchone.return_value = (27,)
        self.assertEqual(estoque.inserir(conexao, 4, 7, "A", "saida", 2, item_venda_id=9), 27)
        sql, params = conexao.execute.call_args.args
        self.assertIn("INSERT INTO rauvotech.movimentacoes_estoque", sql)
        self.assertEqual(params, (4, 7, "A", "saida", 2, None, None, None, 9, None, None))
        conexao.commit.assert_not_called()

    def test_saldos_por_local_somam_todos_os_tipos(self):
        estoque.listar_locais(4)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("tipo IN ('entrada', 'ajuste_entrada')", sql)
        self.assertIn("GROUP BY localizacao", sql)
        self.assertEqual(params, (4,))

    def test_locais_em_lote_abrem_uma_transacao_e_consultam_uma_vez(self):
        estoque.listar_locais_em_lote([3, 4, 5])
        self.transacao.assert_called_once_with()
        self.cursor.execute.assert_called_once()
        sql, params = self.cursor.execute.call_args.args
        self.assertEqual(params, ([3, 4, 5],))
        self.assertIn("WHERE produto_id = ANY(%s::bigint[])", sql)
        self.assertIn("GROUP BY produto_id, localizacao ORDER BY produto_id, localizacao", sql)
        self.assertNotIn("HAVING", sql)

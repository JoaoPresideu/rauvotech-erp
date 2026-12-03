import unittest
from decimal import Decimal
from unittest.mock import MagicMock

from database import vendas
from services.vendas import ItemOrcamento


class TestVendasDatabase(unittest.TestCase):
    def setUp(self):
        self.conexao = MagicMock()
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value

    def test_busca_parametrizada_e_cliente_opcional(self):
        termo = "NF'_%"
        vendas.listar(self.conexao, termo, "pedido", None, None, 26, 25)
        consulta, parametros = self.cursor.execute.call_args.args
        self.assertNotIn(termo, consulta)
        self.assertIn("LEFT JOIN rauvotech.clientes", consulta)
        self.assertNotIn("c.ativo", consulta)
        self.assertEqual(parametros, ("pedido", "pedido", None, None, None, None, termo, 26, 25))

    def test_aquisicao_valida_ignora_canceladas_e_estornos(self):
        vendas.ultima_aquisicao(self.conexao, 3)
        consulta, parametros = self.conexao.execute.call_args.args
        self.assertIn("c.situacao IN ('recebida_parcialmente', 'recebida')", consulta)
        self.assertIn("NOT EXISTS", consulta)
        self.assertIn("e.estorno_de_id = m.id", consulta)
        self.assertIn("ORDER BY m.ocorrida_em DESC, m.id DESC LIMIT 1", consulta)
        self.assertEqual(parametros, (3,))

    def test_itens_preservam_custo_e_utilizam_total_gerado(self):
        item = ItemOrcamento(4, 2, Decimal("12"), Decimal("4"), Decimal("1.50"))
        vendas.inserir(self.conexao, None, 7, [item])
        consulta, parametros = self.cursor.executemany.call_args.args
        self.assertIn("custo_unitario", consulta)
        self.assertNotIn("total", consulta)
        self.assertEqual(parametros[0][1:], (4, 2, Decimal("12"), Decimal("4"), Decimal("1.50")))
        self.conexao.commit.assert_not_called()

    def test_titulo_vincula_venda_e_cancelamento_preserva_datas(self):
        vendas.inserir_titulo(self.conexao, 8, 7, Decimal("50"), "data")
        consulta, parametros = self.conexao.execute.call_args.args
        self.assertIn("'a_receber'", consulta)
        self.assertNotIn("cliente_id", consulta)
        self.assertEqual(parametros[:2], (8, 7))
        vendas.bloquear_titulos(self.conexao, 8)
        self.assertIn("ORDER BY id FOR UPDATE", self.conexao.execute.call_args.args[0])
        vendas.cancelar(self.conexao, 8, 7, "Motivo")
        consulta, parametros = self.conexao.execute.call_args.args
        self.assertNotIn("faturada_em =", consulta)
        self.assertNotIn("pedido_em =", consulta)
        self.assertEqual(parametros, (7, "Motivo", 8))

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

from database import compras
from services.compras import ItemPedido


class TestComprasDatabase(unittest.TestCase):
    def setUp(self):
        self.conexao = MagicMock()
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value

    def test_listagem_parametriza_filtros_e_preserva_referencias_inativas(self):
        termo = "NF'_%"
        inicio, fim = date(2026, 12, 1), date(2026, 12, 3)
        compras.listar(self.conexao, termo, "pedido", inicio, fim, 26, 25)
        consulta, parametros = self.cursor.execute.call_args.args
        self.assertNotIn(termo, consulta)
        self.assertNotIn("ativo", consulta)
        self.assertEqual(parametros, ("pedido", "pedido", inicio, inicio, fim, fim, termo, 26, 25))

    def test_insercao_usa_total_gerado_e_parametriza_documento(self):
        itens = [ItemPedido(3, 2, Decimal("1"), Decimal("0.5"))]
        compras.inserir(self.conexao, 2, 7, "NF'-%", itens)
        sql, parametros = self.conexao.execute.call_args.args
        self.assertNotIn("NF'-%", sql)
        self.assertEqual(parametros, (2, 7, "NF'-%"))
        sql, linhas = self.cursor.executemany.call_args.args
        self.assertNotIn("total", sql)
        self.assertEqual(linhas[0][1:], (3, 2, Decimal("1"), Decimal("0.5")))
        self.conexao.commit.assert_not_called()

    def test_titulo_vincula_compra_e_cancelamento_preserva_historico(self):
        compras.inserir_titulo(self.conexao, 2, 7, Decimal("1.50"), date(2026, 12, 10))
        sql, parametros = self.conexao.execute.call_args.args
        self.assertIn("a_pagar", sql)
        self.assertNotIn("fornecedor_id", sql)
        self.assertEqual(parametros[:2], (2, 7))
        self.conexao.reset_mock()
        compras.bloquear_titulos(self.conexao, 2)
        compras.cancelar(self.conexao, 2, 7, "Motivo")
        comandos = [chamada.args[0] for chamada in self.conexao.execute.call_args_list]
        self.assertIn("ORDER BY id FOR UPDATE", comandos[0])
        self.assertIn("cancelado_em IS NULL", comandos[1])
        self.assertIn("cancelada_por", comandos[2])
        self.assertTrue(all("DELETE" not in sql for sql in comandos))
        self.conexao.commit.assert_not_called()

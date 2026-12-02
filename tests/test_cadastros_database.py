import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from database import cadastros


class TestCadastrosDatabase(unittest.TestCase):
    def setUp(self):
        transacao = self.enterContext(patch("database.cadastros.transaction"))
        self.conexao = transacao.return_value.__enter__.return_value
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value
        self.versao = datetime(2026, 1, 1, tzinfo=UTC)
        self.produto = {"nome": "Produto", "sku": "A", "categoria_id": 7,
                        "preco_venda": Decimal("1.25"), "estoque_minimo": 2}

    def test_pesquisa_literal_com_parametros_e_paginacao(self):
        termo = "O'Connor%_"
        cadastros.listar("clientes", termo, False, 26, 50)
        consulta, parametros = self.cursor.execute.call_args.args
        sql = consulta.as_string()
        self.assertIn('FROM "rauvotech"."clientes"', sql)
        self.assertIn("strpos(", sql)
        self.assertNotIn(termo, sql)
        self.assertEqual(parametros, (False, termo, 26, 50))

    def test_insercao_produto_verifica_categoria_na_mesma_transacao(self):
        self.conexao.execute.return_value.fetchone.side_effect = [(True,), (15,)]
        self.assertEqual(cadastros.inserir("produtos", self.produto), 15)
        categoria, gravacao = self.conexao.execute.call_args_list
        self.assertIn("FOR SHARE", categoria.args[0])
        self.assertEqual(categoria.args[1], (7,))
        consulta, parametros = gravacao.args
        sql = consulta.as_string()
        self.assertIn('INSERT INTO "rauvotech"."produtos"', sql)
        self.assertNotIn("saldo", sql)
        self.assertNotIn("criado_em", sql)
        self.assertEqual(parametros, ("Produto", "A", 7, Decimal("1.25"), 2))

    def test_categoria_inativa_impede_novo_vinculo(self):
        self.conexao.execute.return_value.fetchone.return_value = (False,)
        with self.assertRaises(cadastros.CategoriaIndisponivel):
            cadastros.inserir("produtos", self.produto)
        self.conexao.execute.assert_called_once()

    def test_edicao_produto_preserva_vinculo_existente_e_timestamp_de_criacao(self):
        self.conexao.execute.return_value.fetchone.side_effect = [(7,), (15,)]
        self.assertTrue(cadastros.atualizar("produtos", 15, self.versao, self.produto))
        self.assertEqual(self.conexao.execute.call_count, 2)
        consulta, parametros = self.conexao.execute.call_args.args
        sql = consulta.as_string()
        self.assertIn("atualizado_em = greatest(clock_timestamp()", sql)
        self.assertIn("WHERE id = %s AND atualizado_em = %s", sql)
        self.assertNotIn("criado_em", sql)
        self.assertEqual(parametros[-2:], (15, self.versao))

    def test_edicao_produto_impede_mudanca_para_categoria_inativa(self):
        self.conexao.execute.return_value.fetchone.side_effect = [(8,), (False,)]
        with self.assertRaises(cadastros.CategoriaIndisponivel):
            cadastros.atualizar("produtos", 15, self.versao, self.produto)
        self.assertEqual(self.conexao.execute.call_count, 2)

    def test_exclusao_exige_versao_no_sql(self):
        self.conexao.execute.return_value.fetchone.return_value = None
        self.assertFalse(cadastros.excluir("servicos", 15, self.versao))
        consulta, parametros = self.conexao.execute.call_args.args
        self.assertEqual(consulta.as_string(),
                         'DELETE FROM "rauvotech"."servicos" WHERE id = %s AND atualizado_em = %s RETURNING id')
        self.assertEqual(parametros, (15, self.versao))

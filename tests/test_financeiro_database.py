import unittest
from decimal import Decimal
from unittest.mock import MagicMock

from database import compras, financeiro as db, ordens_servico, vendas


class TestFinanceiroDatabase(unittest.TestCase):
    def setUp(self):
        self.conexao = MagicMock()
        self.cursor = self.conexao.cursor.return_value.__enter__.return_value
        self.cursor.execute.return_value = self.cursor

    def test_filtros_antes_da_paginacao_e_contraparte_historica(self):
        filtros = {"descricao": "Entrada'); SELECT 1", "tipo": "a_receber"}
        db.listar(self.conexao, filtros, 26, 25)
        sql, parametros = self.cursor.execute.call_args.args
        self.assertEqual(parametros, dict(filtros, limite=26, deslocamento=25))
        self.assertNotIn(filtros["descricao"], sql)
        self.assertLess(sql.index("WHERE (%(id)"), sql.index("ORDER BY vencimento_em, id LIMIT"))
        self.assertIn("COALESCE(v.cliente_id, os.cliente_id, l.cliente_id)", sql)
        self.assertIn("COALESCE(c.fornecedor_id, l.fornecedor_id)", sql)
        self.assertNotIn(".ativo", sql)

    def test_saldos_calculados_e_validacao_do_historico(self):
        db.consultar(self.conexao, 4)
        sql, parametros = self.cursor.execute.call_args.args
        self.assertEqual(parametros, (4,))
        for trecho in (
            "THEN m.valor ELSE -m.valor", "acumulado < 0 OR acumulado > l.valor",
            "o.meio <> m.meio", "THEN 'inconsistente'", "THEN 'cancelado'",
            "THEN 'aberto'", "THEN 'liquidado'", "ELSE 'parcial'",
            "THEN l.valor - h.liquidado ELSE 0",
        ):
            self.assertIn(trecho, sql)

    def test_consultas_comerciais_usam_o_mesmo_historico_financeiro(self):
        for repositorio in (compras, vendas, ordens_servico):
            with self.subTest(repositorio=repositorio.__name__):
                repositorio.titulos(self.conexao, 4)
                sql, parametros = self.cursor.execute.call_args.args
                self.assertEqual(parametros, (4,))
                self.assertIn(db.HISTORICO, sql)
                self.assertIn("h.liquidado, h.invalido AS inconsistente", sql)

    def test_bloqueio_independente_somente_no_titulo(self):
        db.bloquear(self.conexao, 4)
        sql, parametros = self.conexao.execute.call_args.args
        self.assertEqual(parametros, (4,))
        self.assertIn("FROM rauvotech.lancamentos_financeiros WHERE id = %s FOR UPDATE", sql)
        self.assertNotIn("JOIN", sql)

    def test_registro_usa_mesmo_instante_do_banco_para_as_duas_datas(self):
        self.conexao.execute.return_value.fetchone.return_value = (11,)
        self.assertEqual(db.inserir_movimento(self.conexao, 4, 2, "estorno", Decimal("20"), "PIX", "Teste", 8), 11)
        sql, parametros = self.conexao.execute.call_args.args
        self.assertEqual(parametros, (4, 2, "estorno", Decimal("20"), "PIX", "Teste", 8))
        self.assertIn("clock_timestamp()", sql)
        self.assertIn("agora, agora", sql)

    def test_movimentos_preservam_originais_e_titulos_cancelados(self):
        db.listar_movimentos(self.conexao, {"busca": "ABC"}, 26, 25)
        sql, parametros = self.cursor.execute.call_args.args
        self.assertEqual(parametros, {"busca": "ABC", "limite": 26, "deslocamento": 25})
        self.assertIn("e.estorno_de_id = m.id", sql)
        self.assertIn("(l.tipo = 'a_receber') = (m.natureza = 'liquidacao')", sql)
        self.assertNotIn("cancelado_em IS NULL", sql)
        self.assertIn("ORDER BY m.ocorrida_em DESC, m.id DESC LIMIT", sql)

    def test_caixa_usa_ocorrencia_do_estorno_e_competencia_usa_titulos(self):
        self.cursor.fetchall.return_value = [{}]
        db.fluxo(self.conexao, "início", "fim")
        total, diario = [chamada.args[0] for chamada in self.cursor.execute.call_args_list]
        self.assertIn("sum(efeito), 0) FROM movimentos WHERE ocorrida_em <", total)
        self.assertIn("WHERE ocorrida_em >=", total)
        self.assertIn("interval '3 hours'", diario)
        self.assertNotIn("cancelado_em", total + diario)
        db.competencia(self.conexao, "início", "fim")
        sql = self.cursor.execute.call_args.args[0]
        self.assertIn("FROM rauvotech.lancamentos_financeiros", sql)
        self.assertIn("WHERE competencia_em >= %s AND competencia_em < %s", sql)
        self.assertNotIn("JOIN", sql)

    def test_fluxo_diario_soma_apenas_o_valor_das_movimentacoes(self):
        self.cursor.fetchall.return_value = [{}]
        db.fluxo(self.conexao, "início", "fim")
        sql, parametros = self.cursor.execute.call_args_list[1].args
        self.assertEqual(parametros, ("início", "fim"))
        self.assertIn("SELECT m.valor, m.natureza, m.ocorrida_em, l.tipo", sql)
        self.assertIn("WHERE m.ocorrida_em >= %s AND m.ocorrida_em < %s", sql)
        self.assertIn("FROM movimentos", sql)
        self.assertEqual(sql.count("sum(movimentos.valor)"), 4)
        self.assertNotIn("sum(valor)", sql)

    def test_fluxo_sem_diario_executa_apenas_a_consulta_de_totais(self):
        total = {"anterior": Decimal("12")}
        self.cursor.fetchall.return_value = [total]
        self.assertEqual(db.fluxo(self.conexao, "início", "fim", com_diario=False), (total, []))
        self.cursor.execute.assert_called_once()
        self.assertNotIn("GROUP BY 1", self.cursor.execute.call_args.args[0])

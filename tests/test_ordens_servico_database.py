import unittest
from unittest.mock import MagicMock

from database import ordens_servico as db
from services.ordens_servico import validar_item


class TestOrdensServicoDatabase(unittest.TestCase):
    def setUp(self):
        self.conexao = MagicMock()

    def test_insercao_de_itens_na_conexao_do_chamador(self):
        itens = [validar_item(2, None, 1, "10", "7", "1"), validar_item(None, 3, 2, "5", "0", "0")]
        db.inserir_itens(self.conexao, 9, itens)
        cursor = self.conexao.cursor.return_value.__enter__.return_value
        consulta, parametros = cursor.executemany.call_args.args
        self.assertNotIn("total", consulta)
        self.assertEqual([linha[:4] for linha in parametros], [(9, 2, None, 1), (9, None, 3, 2)])
        self.conexao.commit.assert_not_called()

    def test_transicao_usa_mesmo_instante_e_estado_anterior_no_evento(self):
        self.conexao.execute.return_value.fetchone.return_value = ("instante",)
        db.transicionar(self.conexao, 8, 2, "concluida", "cancelada", "Justificativa")
        consulta, atualizacao, historico = self.conexao.execute.call_args_list
        self.assertIn("clock_timestamp()", consulta.args[0])
        self.assertEqual(atualizacao.args[1]["quando"], "instante")
        self.assertEqual(historico.args[1], (8, 2, "concluida", "cancelada", "instante", "Justificativa"))

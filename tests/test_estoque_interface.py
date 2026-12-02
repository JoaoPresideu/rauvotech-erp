import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from services import estoque


class TestEstoqueInterface(unittest.TestCase):
    def setUp(self):
        self.produto = {"id": 3, "nome": "Produto de teste", "sku": "TESTE", "categoria": "Categoria",
                        "ativo": True, "saldo": 2, "estoque_minimo": 2}
        self.enterContext(patch.object(estoque, "listar_saldos", return_value=[self.produto]))
        self.enterContext(patch.object(estoque, "listar_locais", return_value=[{"localizacao": "A", "saldo": 2}]))
        data = datetime(2026, 1, 1, tzinfo=UTC)
        movimento = {"id": 10, "produto_id": 3, "nome": self.produto["nome"], "sku": self.produto["sku"],
                     "localizacao": "A", "tipo": "ajuste_entrada", "quantidade": 2, "quantidade_contada": 2,
                     "item_compra_id": None, "item_venda_id": None, "item_ordem_servico_id": None,
                     "estorno_de_id": None, "estornada": False, "motivo": "Contagem", "usuario_id": 7,
                     "responsavel": "Gestor", "ocorrida_em": data, "registrada_em": data}
        self.historico = self.enterContext(patch.object(estoque, "listar_historico", return_value=[movimento]))
        self.ajuste = self.enterContext(patch.object(estoque, "registrar_ajuste", return_value=43))
        self.inventario = self.enterContext(patch.object(estoque, "registrar_inventario", return_value=None))
        self.enterContext(patch.object(estoque, "consultar_posicao", return_value=(2, 1)))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.estoque import mostrar_estoque\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_estoque(UsuarioAutorizado(7, 'Usuário de teste', {perfil!r}))\n",
            default_timeout=30,
        )
        app.secrets["ambiente_de_teste"] = True
        app.run()
        self.assertFalse(app.exception)
        return app

    def escolher_local(self, app, secao):
        app.radio[0].set_value(secao).run()
        app.selectbox(key=f"estoque:7:{secao}:produto").select(3).run()
        app.selectbox(key=f"estoque:7:{secao}:3:local_existente").select("A").run()
        self.assertFalse(app.exception)

    def test_funcionario_consulta_limite_e_historico_sem_gravacao(self):
        app = self.abrir("funcionario")
        self.assertEqual(app.radio[0].options, ["Saldos", "Histórico"])
        self.assertEqual(app.dataframe[0].value.iloc[0]["Nível"], "No limite")
        app.radio[0].set_value("Histórico").run()
        self.assertFalse(app.exception)
        self.historico.assert_called_once()
        self.assertEqual(app.dataframe[0].value.iloc[0]["Origem"], "Inventário")
        self.assertFalse(app.button)

    def test_gestor_registra_ajuste_com_justificativa_e_local(self):
        app = self.abrir("gestor")
        self.escolher_local(app, "Ajuste manual")
        app.radio[1].set_value("saida")
        app.text_area[0].set_value("Perda identificada")
        next(item for item in app.button if item.label == "Registrar ajuste").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.ajuste.call_args.args[1:], (3, "A", "saida", 1, "Perda identificada"))
        self.assertEqual(app.success[0].value, "Ajuste #43 registrado.")

    def test_inventario_envia_revisao_da_consulta_e_exibe_conferencia(self):
        app = self.abrir("administrador")
        self.escolher_local(app, "Inventário")
        next(item for item in app.button if item.label == "Consultar saldo para contagem").click().run()
        app.number_input[0].set_value(2)
        app.text_area[0].set_value("Contagem")
        next(item for item in app.button if item.label == "Conferir inventário").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.inventario.call_args.args[1:], (3, "A", 2, "Contagem", 1))
        self.assertEqual(app.success[0].value, "Contagem confere com o saldo.")

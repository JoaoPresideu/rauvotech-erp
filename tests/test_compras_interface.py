import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from services import compras


class TestComprasInterface(unittest.TestCase):
    def setUp(self):
        data = datetime(2026, 12, 3, tzinfo=UTC)
        self.compra = {
            "id": 8, "fornecedor": "Fornecedor", "situacao": "pedido", "responsavel": "Gestor",
            "criada_em": data, "recebida_em": None, "cancelada_em": None, "referencia_documento": "NF-01",
            "revisao": 0, "total": Decimal("0"), "movimentos": [], "titulos": [],
            "itens": [{"id": 3, "produto": "Mouse", "sku": "MOU", "quantidade": 2, "recebida": 0,
                       "pendente": 2, "custo_unitario": Decimal("0"), "desconto": Decimal("0")}],
        }
        self.enterContext(patch.object(compras, "listar", return_value=[self.compra]))
        self.enterContext(patch.object(compras, "consultar", return_value=self.compra))
        self.receber = self.enterContext(patch.object(compras, "receber", return_value=Decimal("0")))
        self.cancelar = self.enterContext(patch.object(compras, "cancelar"))
        self.registrar = self.enterContext(patch.object(compras, "registrar", return_value=8))
        self.enterContext(patch("services.cadastros.listar", return_value=[{"id": 9, "nome": "Cadastro"}]))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.compras import mostrar_compras\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_compras(UsuarioAutorizado(7, 'Teste', {perfil!r}))\n",
            default_timeout=30,
        )
        app.secrets["ambiente_de_teste"] = True
        app.run()
        self.assertFalse(app.exception)
        return app

    def selecionar(self, app):
        app.selectbox(key="compras:7:compra").select(8).run()
        self.assertFalse(app.exception)

    def clicar(self, app, rotulo):
        next(botao for botao in app.button if botao.label == rotulo).click().run()
        self.assertFalse(app.exception)

    def test_funcionario_consulta_sem_acoes_de_escrita(self):
        app = self.abrir("funcionario")
        self.selecionar(app)
        self.assertFalse(app.radio)
        self.assertEqual(len(app.dataframe), 2)
        self.assertNotIn("Preparar operações", [botao.label for botao in app.button])
        self.receber.assert_not_called()
        self.cancelar.assert_not_called()

    def test_consulta_exibe_data_moeda_e_ausencia_em_portugues(self):
        self.compra.update(criada_em=datetime(2026, 12, 3, 15, tzinfo=UTC),
                           total=Decimal("1234.56"), referencia_documento=None)
        app = self.abrir("funcionario")

        linha = app.dataframe[0].value.iloc[0]
        self.assertEqual(linha["Criação"], "03/12/2026 12:00")
        self.assertEqual(linha["Total"], "R$ 1.234,56")
        self.assertEqual(linha["Documento"], "—")
        self.assertEqual(app.selectbox(key="compras:7:compra").proto.placeholder, "Selecione uma compra")
        self.assertEqual(app.date_input(key="compras:7:inicio").proto.format, "DD/MM/YYYY")

    def test_gestor_recebe_so_ao_confirmar(self):
        app = self.abrir("gestor")
        self.selecionar(app)
        self.clicar(app, "Preparar operações")
        app.number_input[0].set_value(1).run()
        self.receber.assert_not_called()
        next(campo for campo in app.text_input if campo.label == "Localização de recebimento").set_value("A01")
        self.clicar(app, "Confirmar recebimento")
        self.assertEqual(self.receber.call_args.args[1:], (8, 0, {3: 1}, "A01", None))
        self.receber.assert_called_once()

    def test_administrador_prepara_pedido_sem_gravar_ao_incluir_item(self):
        app = self.abrir("administrador")
        app.radio[0].set_value("Nova compra").run()
        app.selectbox(key="compras:7:fornecedor").select(9).run()
        app.selectbox(key="compras:7:produto").select(9).run()
        next(campo for campo in app.text_input if campo.label == "Custo unitário").set_value("32,51")
        self.clicar(app, "Adicionar item")
        self.registrar.assert_not_called()
        self.clicar(app, "Registrar pedido")
        self.registrar.assert_called_once()
        self.assertEqual(app.success[0].value, "Pedido #8 registrado.")

    def test_revisao_mudou_com_formulario_aberto(self):
        app = self.abrir("gestor")
        self.selecionar(app)
        self.clicar(app, "Preparar operações")
        self.compra["revisao"] = 1
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(app.warning)
        self.assertNotIn("Confirmar recebimento", [botao.label for botao in app.button])
        self.receber.assert_not_called()

    def test_cancelamento_envia_confirmacao_e_justificativa(self):
        app = self.abrir("gestor")
        self.selecionar(app)
        self.clicar(app, "Preparar operações")
        app.text_area[0].set_value("Pedido incorreto")
        app.checkbox[0].check()
        self.cancelar.assert_not_called()
        self.clicar(app, "Cancelar compra")
        self.assertEqual(self.cancelar.call_args.args[1:], (8, 0, "Pedido incorreto"))
        self.assertEqual(self.cancelar.call_args.kwargs, {"confirmado": True})
        self.assertEqual(app.success[0].value, "Compra cancelada.")

    def test_compra_cancelada_preserva_quantidade_solicitada_sem_exibir_pendencia(self):
        self.compra.update(situacao="cancelada", cancelada_em=self.compra["criada_em"])
        app = self.abrir("gestor")
        self.selecionar(app)
        tabela = app.dataframe[1].value
        self.assertEqual(tabela["Solicitada"].tolist(), [2])
        self.assertNotIn("Pendente", tabela.columns)
        self.assertNotIn("Preparar operações", [botao.label for botao in app.button])

import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from services import cadastros


class TestCadastrosInterface(unittest.TestCase):
    def setUp(self):
        agora = datetime(2026, 1, 1, tzinfo=UTC)
        registro = {"id": 51, "nome": "Registro de teste", "documento": None, "email": None,
                    "telefone": None, "ativo": True, "criado_em": agora, "atualizado_em": agora}
        self.listar = self.enterContext(patch.object(cadastros, "listar", return_value=[registro]))
        self.criar = self.enterContext(patch.object(cadastros, "criar", return_value=52))
        self.excluir = self.enterContext(patch.object(cadastros, "excluir"))
        self.categorias = self.enterContext(patch.object(cadastros, "listar_categorias", return_value=[]))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.cadastros import mostrar_cadastros\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_cadastros(UsuarioAutorizado(42, 'Pessoa de teste', {perfil!r}))\n",
            default_timeout=30,
        )
        app.secrets["ambiente_de_teste"] = True
        app.run()
        self.assertFalse(app.exception)
        return app

    def test_funcionario_pode_selecionar_sem_acoes_de_escrita(self):
        app = self.abrir("funcionario")
        app.selectbox(key="cadastros:42:clientes:registro").select(51).run()
        self.assertFalse(app.exception)
        self.assertIn("Criado em", app.caption[0].value)
        self.assertFalse(app.button)

    def test_gestor_cria_e_recebe_retorno_de_sucesso(self):
        app = self.abrir("gestor")
        campo = next(item for item in app.text_input if item.label == "Nome (obrigatório)")
        campo.set_value("Nome de teste")
        next(item for item in app.button if item.label == "Criar registro").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.criar.call_args.args[2]["nome"], "Nome de teste")
        self.assertEqual(app.success[0].value, "Registro criado.")

    def test_administrador_confirma_exclusao_do_registro_selecionado(self):
        app = self.abrir("administrador")
        app.selectbox(key="cadastros:42:clientes:registro").select(51).run()
        self.assertFalse(app.exception)
        app.checkbox[0].check()
        next(item for item in app.button if item.label == "Excluir registro").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.excluir.call_args.args[1:3], ("clientes", 51))
        self.assertEqual(self.excluir.call_args.kwargs, {"confirmado": True})

    def test_confirmacao_antiga_nao_exclui_registro_modificado(self):
        app = self.abrir("administrador")
        app.selectbox(key="cadastros:42:clientes:registro").select(51).run()
        self.listar.return_value[0]["atualizado_em"] = datetime(2026, 1, 2, tzinfo=UTC)
        app.checkbox[0].check()
        next(item for item in app.button if item.label == "Excluir registro").click().run()
        self.assertFalse(app.exception)
        self.excluir.assert_not_called()

    def test_produto_oferece_categoria_inativa_apenas_no_vinculo_existente(self):
        cliente = self.listar.return_value[0]
        produto = {**cliente, "categoria_id": 1, "sku": "A", "preco_venda": Decimal("2.50"),
                   "estoque_minimo": 0}
        self.listar.side_effect = lambda usuario, entidade, *args, **kwargs: (
            [produto] if entidade == "produtos" else [cliente]
        )
        self.categorias.return_value = [
            {"id": 1, "nome": "Categoria anterior", "ativo": False},
            {"id": 2, "nome": "Categoria disponível", "ativo": True},
        ]
        app = self.abrir("gestor")
        app.radio[0].set_value("produtos").run()
        app.selectbox(key="cadastros:42:produtos:registro").select(51).run()
        self.assertFalse(app.exception)
        novo, editar = (item for item in app.selectbox if item.label == "Categoria (obrigatória)")
        self.assertEqual(novo.options, ["Categoria disponível · #2"])
        self.assertIn("Categoria anterior · #1 (inativa)", editar.options)
        self.assertEqual(editar.value, 1)

import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from modules.vendas import comprovante_html
from services import vendas


class TestVendasInterface(unittest.TestCase):
    def setUp(self):
        self.data = datetime(2026, 12, 3, 14, tzinfo=UTC)
        self.item = {"id": 3, "produto_id": 4, "produto": "<Mouse>", "sku": "MOU", "produto_ativo": True,
                     "quantidade": 2, "preco_unitario": Decimal("10"), "custo_unitario": Decimal("7.63"),
                     "desconto": Decimal("1"), "total": Decimal("19")}
        self.venda = {"id": 8, "cliente": "<Cliente>", "situacao": "pedido", "responsavel": "Gestor",
                      "criada_em": self.data, "pedido_em": self.data, "faturada_em": None, "cancelada_em": None,
                      "referencia_faturamento": None, "responsavel_faturamento": None, "itens": [self.item],
                      "total": Decimal("19"), "movimentos": [], "titulos": []}
        self.enterContext(patch.object(vendas, "listar", return_value=[self.venda]))
        self.enterContext(patch.object(vendas, "consultar", return_value=self.venda))
        self.registrar = self.enterContext(patch.object(vendas, "registrar", return_value=8))
        self.confirmar = self.enterContext(patch.object(vendas, "confirmar_pedido"))
        self.faturar = self.enterContext(patch.object(vendas, "faturar"))
        self.cancelar = self.enterContext(patch.object(vendas, "cancelar"))
        self.sugerir = self.enterContext(patch.object(vendas, "sugerir_custo", return_value=None))
        self.conferencia = vendas.Conferencia(8, self.data, ((3, "A01"),),
                                               (vendas.PosicaoSaida(4, "A01", 2, 5, 1),))
        self.enterContext(patch.object(vendas, "conferir_faturamento", return_value=self.conferencia))
        self.locais = self.enterContext(patch("services.estoque.listar_locais_em_lote",
                                             return_value={4: [{"localizacao": "A01", "saldo": 5}]}))
        self.enterContext(patch("services.cadastros.listar", return_value=[
            {"id": 4, "nome": "Mouse", "sku": "MOU", "preco_venda": Decimal("59.90")},
        ]))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.vendas import mostrar_vendas\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_vendas(UsuarioAutorizado(7, 'Teste', {perfil!r}))\n",
            default_timeout=30,
        )
        app.secrets["ambiente_de_teste"] = True
        app.run()
        self.assertFalse(app.exception)
        return app

    def abrir_detalhe(self, perfil):
        app = self.abrir(perfil)
        app.selectbox(key="vendas:7:venda").select(8).run()
        self.assertFalse(app.exception)
        return app

    def clicar(self, app, rotulo):
        next(botao for botao in app.button if botao.label == rotulo).click().run()
        self.assertFalse(app.exception)

    def test_funcionario_consulta_e_acessa_comprovante_sem_escrita(self):
        self.venda.update(situacao="faturada", faturada_em=self.data)
        app = self.abrir_detalhe("funcionario")
        self.assertFalse(app.radio)
        self.assertTrue(app.get("download_button"))
        self.assertTrue(app.get("download_button")[0].proto.ignore_rerun)
        self.assertNotIn("Cancelar venda", [b.label for b in app.button])
        self.faturar.assert_not_called()

    def test_orcamento_expoe_preco_e_exige_custo(self):
        app = self.abrir("administrador")
        app.radio[0].set_value("Novo orçamento").run()
        app.checkbox[0].check().run()
        app.selectbox(key="vendas:7:produto").select(4).run()
        self.assertEqual(next(t for t in app.text_input if t.label == "Preço unitário").value, "59,90")
        custo = next(t for t in app.text_input if t.label == "Custo unitário")
        self.assertEqual(custo.value, "")
        self.clicar(app, "Adicionar item")
        self.assertIn("custo unitário", app.error[0].value)
        next(t for t in app.text_input if t.label == "Custo unitário").set_value("12")
        self.clicar(app, "Adicionar item")
        self.registrar.assert_not_called()
        self.clicar(app, "Registrar orçamento")
        self.assertIsNone(self.registrar.call_args.args[1])
        self.assertEqual(self.registrar.call_args.args[2][0].custo_unitario, Decimal("12"))

    def test_custo_sugerido_preenche_campo_editavel(self):
        self.sugerir.return_value = Decimal("22.08")
        app = self.abrir("gestor")
        app.radio[0].set_value("Novo orçamento").run()
        app.selectbox(key="vendas:7:produto").select(4).run()
        self.assertEqual(next(t for t in app.text_input if t.label == "Custo unitário").value, "22,08")

    def test_faturamento_requer_conferencia_e_envia_formulario(self):
        app = self.abrir_detalhe("gestor")
        app.selectbox(key="vendas:7:8:pedido:local:3").select("A01").run()
        self.clicar(app, "Conferir disponibilidade")
        self.faturar.assert_not_called()
        next(t for t in app.text_input if t.label == "Referência de faturamento").set_value("NF-9")
        next(d for d in app.date_input if d.label == "Vencimento da conta a receber").set_value(self.data.date())
        self.clicar(app, "Faturar pedido")
        self.faturar.assert_called_once()
        self.assertEqual(self.faturar.call_args.args[1:], (8, self.conferencia, "NF-9", self.data.date()))

    def test_faturamento_consulta_um_lote_e_preserva_seletores_por_item(self):
        self.venda["itens"] = [self.item, dict(self.item, id=5), dict(self.item, id=6, produto_id=9)]
        self.locais.return_value = {4: [{"localizacao": "A01", "saldo": 5}, {"localizacao": "B", "saldo": 0}], 9: []}
        with patch("services.estoque.listar_locais") as individual:
            app = self.abrir_detalhe("gestor")
        self.locais.assert_called_once()
        self.assertEqual(self.locais.call_args.args[1], [4, 4, 9])
        individual.assert_not_called()
        for item_id in (3, 5):
            opcoes = app.selectbox(key=f"vendas:7:8:pedido:local:{item_id}").options
            self.assertEqual(opcoes, ["A01 · 5 un.", "B · 0 un."])
        self.assertEqual(app.selectbox(key="vendas:7:8:pedido:local:6").options, [])

    def test_confirmacao_e_cancelamento_dependem_de_submit(self):
        self.venda.update(situacao="orcamento", pedido_em=None)
        app = self.abrir_detalhe("gestor")
        self.confirmar.assert_not_called()
        self.clicar(app, "Confirmar pedido")
        self.confirmar.assert_called_once()
        app.text_area[0].set_value("Correção")
        app.checkbox[0].check()
        self.cancelar.assert_not_called()
        self.clicar(app, "Cancelar venda")
        self.assertEqual(self.cancelar.call_args.args[1:], (8, "orcamento", "Correção"))
        self.assertEqual(self.cancelar.call_args.kwargs, {"confirmado": True})

    def test_comprovante_tem_dados_comerciais_e_escapa_texto(self):
        self.venda.update(situacao="cancelada", faturada_em=self.data, cancelada_em=self.data,
                          responsavel_faturamento="Operadora", referencia_faturamento="<X>")
        html = comprovante_html(self.venda)
        for texto in ("RauvoTech ERP", "#8", "03/12/2026 11:00", "VENDA CANCELADA", "não fiscal",
                      "não comprova pagamento", "&lt;Cliente&gt;", "&lt;Mouse&gt;", "&lt;X&gt;",
                      ">2<", "R$ 10,00", "R$ 1,00", "R$ 19,00", "Operadora"):
            self.assertIn(texto, html)
        self.assertNotIn("7,63", html)
        self.assertNotIn("<Mouse>", html)
        with self.assertRaises(vendas.VendaErro):
            comprovante_html(dict(self.venda, faturada_em=None))

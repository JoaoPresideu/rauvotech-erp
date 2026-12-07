import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from services import financeiro as fin


class TestFinanceiroInterface(unittest.TestCase):
    def setUp(self):
        data = datetime(2026, 12, 4, 3, tzinfo=UTC)
        self.titulo = dict(
            id=4, descricao="Aluguel", origem="avulso", documento_id=None, referencia=None, contraparte=None,
            tipo="a_pagar", valor=Decimal("100"), pendente=Decimal("100"), liquidado=Decimal("0"),
            situacao="aberto", vencimento="Vence hoje", revisao=0,
            competencia_em=data, vencimento_em=data, criado_em=data, responsavel="Gestor",
            cancelado_em=None, responsavel_cancelamento=None, motivo_cancelamento=None,
        )
        caixa = dict.fromkeys(("anterior", "saldo_inicial", "saldo_final", "saldo_periodo",
                              "recebimentos_brutos", "estornos_recebimentos", "recebimentos_liquidos",
                              "pagamentos_brutos", "estornos_pagamentos", "pagamentos_liquidos"), 0)
        self.resumo = self.enterContext(patch.object(
            fin, "resumo", return_value=dict(posicao={}, competencia={}, caixa=caixa, dias=[]),
        ))
        self.enterContext(patch.object(fin, "listar", return_value=[self.titulo]))
        self.detalhe = self.enterContext(patch.object(fin, "consultar_detalhe", return_value=(self.titulo, [])))
        self.consultar = self.enterContext(patch.object(fin, "consultar"))
        self.listar_movimentos = self.enterContext(patch.object(fin, "listar_movimentos"))
        self.liquidar = self.enterContext(patch.object(fin, "liquidar"))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.financeiro import mostrar_financeiro\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_financeiro(UsuarioAutorizado(2, 'Teste', {perfil!r}))\n",
            default_timeout=30,
        ).run()
        app.radio[0].set_value("Contas a pagar").run()
        app.selectbox(key="fin_a_pagar_titulo").select(4).run()
        self.assertFalse(app.exception)
        return app

    def test_funcionario_consulta_sem_operacoes(self):
        app = self.abrir("funcionario")
        self.assertNotIn("Novo lançamento", app.radio[0].options)
        self.assertNotIn("Registrar pagamento", {botao.label for botao in app.button})
        self.assertNotIn("Cancelar lançamento", {botao.label for botao in app.button})
        self.liquidar.assert_not_called()
        self.detalhe.assert_called_once()
        self.assertEqual(self.detalhe.call_args.args[1], 4)
        self.assertEqual(self.detalhe.call_args.kwargs, {"limite": 26, "deslocamento": 0})
        self.consultar.assert_not_called()
        self.listar_movimentos.assert_not_called()

    def test_resumo_solicita_diario_apenas_quando_marcado(self):
        app = AppTest.from_string(
            "from modules.financeiro import mostrar_financeiro\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            "mostrar_financeiro(UsuarioAutorizado(2, 'Teste', 'funcionario'))\n",
            default_timeout=30,
        ).run()
        self.assertFalse(app.exception)
        self.resumo.assert_called_once()
        self.assertEqual(self.resumo.call_args.kwargs, {"com_diario": False})
        self.resumo.reset_mock()
        app.checkbox[0].check().run()
        self.assertFalse(app.exception)
        self.resumo.assert_called_once()
        self.assertEqual(self.resumo.call_args.kwargs, {"com_diario": True})

    def test_gestor_liquida_so_na_submissao_e_envia_revisao(self):
        app = self.abrir("gestor")
        self.assertIn("Novo lançamento", app.radio[0].options)
        app.run()
        self.liquidar.assert_not_called()
        next(campo for campo in app.text_input if campo.label == "Valor em reais").set_value("12,34")
        next(campo for campo in app.selectbox if campo.label == "Meio").select("PIX")
        next(campo for campo in app.checkbox if campo.label == "Confirmo a liquidação").check()
        next(botao for botao in app.button if botao.label == "Registrar pagamento").click().run()
        self.assertFalse(app.exception)
        self.liquidar.assert_called_once()
        self.assertEqual(self.liquidar.call_args.args[1:], (4, "12,34", "PIX", 0))
        self.assertEqual(self.liquidar.call_args.kwargs, {"confirmado": True})

    def test_titulo_comercial_indica_modulo_de_origem_para_cancelar(self):
        self.titulo.update(origem="compra", documento_id=7)
        app = self.abrir("administrador")
        self.assertNotIn("Cancelar lançamento", {botao.label for botao in app.button})
        self.assertTrue(any("módulo Compras" in alerta.value for alerta in app.info))

    def test_criacao_confirmada_aposenta_formulario_e_aceita_nova_confirmacao(self):
        with (patch("services.cadastros.listar", return_value=[]),
              patch.object(fin, "criar", side_effect=(11, 12)) as criar):
            app = self.abrir("gestor")
            app.radio[0].set_value("Novo lançamento").run()
            app.run()
            criar.assert_not_called()

            def preencher():
                next(c for c in app.text_input if c.label == "Descrição").set_value("Aluguel")
                next(c for c in app.text_input if c.label == "Valor em reais").set_value("10")
                next(c for c in app.checkbox if c.label.startswith("Confirmo a criação")).check()
                return next(b for b in app.button if b.label == "Criar lançamento")

            anterior = preencher()
            anterior.click().run()
            self.assertFalse(app.exception)
            criar.assert_called_once()
            self.assertTrue(criar.call_args.kwargs["confirmado"])
            atual = next(b for b in app.button if b.label == "Criar lançamento")
            self.assertNotEqual(anterior.key, atual.key)
            self.assertFalse(next(c for c in app.checkbox if c.label.startswith("Confirmo a criação")).value)
            app.run()
            criar.assert_called_once()
            preencher().click().run()
            self.assertFalse(app.exception)
            self.assertEqual(criar.call_count, 2)
            self.assertEqual(criar.call_args_list[0], criar.call_args_list[1])

import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from modules.ordens_servico import comprovante_html
from services import ordens_servico as os


class TestOrdensServicoInterface(unittest.TestCase):
    def setUp(self):
        data = datetime(2026, 12, 3, 14, tzinfo=UTC)
        self.ordem = {
            "id": 3, "situacao": "em_execucao", "revisao": 5, "cliente": "<Cliente>", "equipamento": "<PC>",
            "numero_serie": None, "problema": "<script>alert(1)</script>", "diagnostico": "Exame",
            "tecnico_id": 2, "tecnico": "Técnico", "aberta_em": data, "responsavel": "Gestor",
            "concluida_em": None, "entregue_em": None, "cancelada_em": None, "responsavel_cancelamento": None,
            "motivo_cancelamento": None, "total": Decimal("20"), "titulos": [], "movimentos": [],
            "historico": [{"situacao_anterior": None, "situacao_nova": "aberta", "ocorrida_em": data,
                           "responsavel": "Gestor", "observacao": None}],
            "itens": [{"id": 10, "produto_id": None, "servico_id": 3, "nome": "<Formatação>",
                       "quantidade": 1, "preco_unitario": Decimal("20"), "custo_unitario": Decimal("8.65"),
                       "desconto": Decimal("0"), "total": Decimal("20")}],
        }
        self.enterContext(patch.object(os, "listar", return_value=[self.ordem]))
        self.enterContext(patch.object(os, "consultar", return_value=self.ordem))

    def abrir(self, perfil):
        app = AppTest.from_string(
            "from modules.ordens_servico import mostrar_ordens_servico\n"
            "from services.autorizacao import UsuarioAutorizado\n"
            f"mostrar_ordens_servico(UsuarioAutorizado(2, 'Teste', {perfil!r}))\n",
            default_timeout=30,
        ).run()
        app.selectbox(key="ordens-servico:2:os").select(3).run()
        self.assertFalse(app.exception)
        return app

    def test_html_escapa_dados_e_oculta_custos(self):
        html = comprovante_html(self.ordem)
        for texto in ("Orçamento de ordem de serviço", "RauvoTech ERP", "&lt;Cliente&gt;", "&lt;Formatação&gt;",
                      "&lt;script&gt;", "03/12/2026 11:00", "não fiscal", "R$ 20,00"):
            self.assertIn(texto, html)
        for texto in ("<script>", "8,65", "None", "Custo"):
            self.assertNotIn(texto, html)
        self.ordem.update(situacao="cancelada", concluida_em=self.ordem["aberta_em"], motivo_cancelamento="<Motivo>")
        html = comprovante_html(self.ordem)
        self.assertIn("Ordem de serviço concluída", html)
        self.assertIn("ORDEM CANCELADA", html)
        self.assertIn("&lt;Motivo&gt;", html)

    def test_funcionario_consulta_e_baixa_documento_sem_acoes_de_escrita(self):
        app = self.abrir("funcionario")
        self.assertFalse(app.radio)
        self.assertTrue(app.get("download_button"))
        self.assertTrue(app.get("download_button")[0].proto.ignore_rerun)
        self.assertEqual({b.label for b in app.button}, {"Anterior", "Próxima"})

    def test_conclusao_de_servicos_sem_local_e_sem_gravacao_em_rerun(self):
        conferencia = os.Conferencia(3, 5, (), ())
        with (patch.object(os, "conferir_conclusao", return_value=conferencia) as conferir,
              patch.object(os, "concluir") as concluir,
              patch("services.estoque.listar_locais") as listar_locais,
              patch("services.estoque.listar_locais_em_lote") as lote):
            app = self.abrir("gestor")
            app.run()
            conferir.assert_not_called()
            listar_locais.assert_not_called()
            lote.assert_not_called()
            next(b for b in app.button if b.label == "Conferir disponibilidade").click().run()
            conferir.assert_called_once()
            self.assertEqual(conferir.call_args.args[1:], (3, {}))
            concluir.assert_not_called()
            self.assertFalse(app.exception)
            self.assertIn("Concluir OS", [b.label for b in app.button])

    def test_conclusao_consulta_um_lote_com_pecas_repetidas_e_sem_local(self):
        servico = self.ordem["itens"][0]
        self.ordem["itens"] += [
            dict(servico, id=11, produto_id=4, servico_id=None, nome="Peça"),
            dict(servico, id=12, produto_id=4, servico_id=None, nome="Peça repetida"),
            dict(servico, id=13, produto_id=9, servico_id=None, nome="Peça sem histórico"),
        ]
        with (patch("services.estoque.listar_locais") as individual,
              patch("services.estoque.listar_locais_em_lote",
                    return_value={4: [{"localizacao": "A", "saldo": 3}], 9: []}) as lote):
            app = self.abrir("gestor")
        lote.assert_called_once()
        self.assertEqual(lote.call_args.args[1], [4, 4, 9])
        individual.assert_not_called()
        self.assertTrue(any("Peça sem histórico" in aviso.value for aviso in app.warning))
        self.assertTrue(next(b for b in app.button if b.label == "Conferir disponibilidade").disabled)

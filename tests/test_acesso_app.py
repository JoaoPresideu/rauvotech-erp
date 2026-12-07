import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from streamlit.testing.v1 import AppTest

from database.usuarios import ConsultaUsuarioErro
from services.autorizacao import UsuarioAutorizado


class ExecucaoInterrompida(BaseException):
    pass


class TestAcessoApp(unittest.TestCase):
    def setUp(self):
        self.st = MagicMock()
        self.st.stop.side_effect = ExecucaoInterrompida
        self.st.session_state = {"usuario_atual": object()}
        self.st.user.to_dict.return_value = {"is_logged_in": True}
        self.st.button.return_value = False
        self.autorizar = self.enterContext(patch("services.autorizacao.autorizar_usuario"))
        self.enterContext(patch.dict(sys.modules, {"streamlit": self.st}))

    def executar_app(self):
        runpy.run_path(str(Path(__file__).resolve().parents[1] / "app.py"))

    def verificar_bloqueio(self):
        with self.assertRaises(ExecucaoInterrompida):
            self.executar_app()
        self.st.navigation.assert_not_called()
        self.assertNotIn("usuario_atual", self.st.session_state)

    def test_diagnostico_conta_uma_execucao_por_passagem_na_navegacao(self):
        self.autorizar.return_value = UsuarioAutorizado(2, "Pessoa de teste", "gestor")
        with (patch.dict(os.environ, {"RAUVOTECH_DIAGNOSTICO": "1"}),
              self.assertLogs("rauvotech.desempenho") as log):
            self.executar_app()
            self.executar_app()
        self.assertEqual(len(log.output), 2)
        self.assertTrue(all("execucoes=1" in linha for linha in log.output))
        self.assertEqual(self.autorizar.call_count, 2)
        self.assertEqual(self.st.navigation.return_value.run.call_count, 2)

    def test_visitante_so_pode_iniciar_login(self):
        self.st.user.to_dict.return_value = {"is_logged_in": False}
        self.st.button.return_value = True
        self.verificar_bloqueio()
        self.st.login.assert_called_once_with()
        self.autorizar.assert_not_called()

    def test_erro_ao_iniciar_login_exibe_mensagem_generica(self):
        self.st.user.to_dict.return_value = {"is_logged_in": False}
        self.st.button.return_value = True
        self.st.login.side_effect = ValueError("detalhe interno")
        self.verificar_bloqueio()
        self.st.error.assert_called_once()
        self.assertNotIn("detalhe interno", self.st.error.call_args.args[0])

    def test_falha_na_leitura_da_sessao_bloqueia_navegacao(self):
        self.st.user.to_dict.side_effect = ValueError("detalhe interno")
        self.verificar_bloqueio()
        self.st.error.assert_called_once()
        self.autorizar.assert_not_called()

    def test_usuario_sem_autorizacao_nao_acessa_navegacao(self):
        self.autorizar.return_value = None
        self.verificar_bloqueio()
        self.st.warning.assert_called_once()

    def test_falha_na_consulta_bloqueia_navegacao(self):
        self.autorizar.side_effect = ConsultaUsuarioErro("detalhe interno")
        self.verificar_bloqueio()
        self.st.error.assert_called_once()
        self.assertNotIn("detalhe interno", self.st.error.call_args.args[0])

    def test_usuario_autorizado_acessa_rotas_e_tem_identidade_exibida(self):
        usuario = UsuarioAutorizado(42, "Nome de teste", "gestor")
        self.autorizar.return_value = usuario
        self.executar_app()
        self.assertIs(self.st.session_state["usuario_atual"], usuario)
        self.st.text.assert_called_once_with(usuario.nome)
        self.st.caption.assert_called_once_with("Gestor")
        caminhos = [chamada.kwargs.get("url_path") for chamada in self.st.Page.call_args_list]
        self.assertEqual(
            caminhos,
            [None, "cadastros", "compras", "vendas", "estoque", "ordens-de-servico", "financeiro"],
        )
        self.st.navigation.return_value.run.assert_called_once_with()

    def test_saida_remove_usuario_e_interrompe_execucao(self):
        self.autorizar.return_value = UsuarioAutorizado(42, "Nome de teste", "gestor")
        self.st.button.return_value = True
        self.verificar_bloqueio()
        self.st.logout.assert_called_once_with()

    def test_inicio_exibe_atalhos_para_as_mesmas_paginas_do_menu(self):
        self.autorizar.return_value = UsuarioAutorizado(42, "Nome de teste", "gestor")
        paginas = [MagicMock() for _ in range(7)]
        self.st.Page.side_effect = paginas
        self.st.columns.side_effect = [[MagicMock() for _ in range(3)] for _ in range(2)]
        self.st.navigation.return_value.run.side_effect = lambda: self.st.Page.call_args_list[0].args[0]()

        self.executar_app()

        self.autorizar.assert_called_once()
        self.st.navigation.assert_called_once_with(paginas)
        self.st.header.assert_any_call("Módulos do sistema")
        self.assertEqual(self.st.columns.call_args_list, [call(3), call(3)])
        self.assertEqual(self.st.page_link.call_args_list,
                         [call(pagina, width="stretch") for pagina in paginas[1:]])


class TestApresentacaoApp(unittest.TestCase):
    def test_inicio_renderiza_banner_e_links_nativos(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
        identidade = MagicMock()
        identidade.to_dict.return_value = {"is_logged_in": True}
        usuario = UsuarioAutorizado(42, "Usuário de teste", "gestor")

        with (patch("streamlit.user", identidade),
              patch("services.autorizacao.autorizar_usuario", return_value=usuario)):
            app.run()

        self.assertFalse(app.exception)
        self.assertTrue(any("Boas-vindas ao RauvoTech ERP" in elemento.proto.body for elemento in app.get("html")))
        self.assertEqual(len(app.get("page_link")), 6)

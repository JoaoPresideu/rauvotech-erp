import unittest
from dataclasses import replace
from unittest.mock import patch

from database.usuarios import ConsultaUsuarioErro, UsuarioCadastrado
from services.autorizacao import UsuarioAutorizado, autorizar_usuario


class TestAutorizacao(unittest.TestCase):
    def setUp(self):
        self.identidade = {
            "is_logged_in": True,
            "iss": "https://accounts.google.com",
            "email_verified": True,
            "email": "  TESTE@EXAMPLE.ORG  ",
            "sub": "subject-de-teste",
        }
        self.cadastro = UsuarioCadastrado(42, "Nome de teste", "gestor", True, None)
        self.buscar = self.enterContext(patch("services.autorizacao.buscar_usuario_por_email"))
        self.buscar.return_value = self.cadastro

    def test_rejeita_identidade_invalida_antes_da_consulta(self):
        casos = {
            "is_logged_in": [False, "true", None],
            "iss": ["https://example.org", None],
            "email_verified": [False, "true", 1, None],
            "email": ["", "sem-arroba", "@example.org", 1, None],
            "sub": [" ", 1, None],
        }
        for campo, valores in casos.items():
            for valor in valores:
                with self.subTest(campo=campo, valor=valor):
                    identidade = self.identidade.copy()
                    if valor is None:
                        identidade.pop(campo)
                    else:
                        identidade[campo] = valor
                    self.assertIsNone(autorizar_usuario(identidade))
        self.buscar.assert_not_called()

    def test_normaliza_email_e_retorna_id_nome_e_perfil_do_cadastro(self):
        for perfil in ("administrador", "gestor", "funcionario"):
            with self.subTest(perfil=perfil):
                self.buscar.reset_mock()
                self.buscar.return_value = replace(self.cadastro, perfil=perfil)
                self.assertEqual(
                    autorizar_usuario(self.identidade),
                    UsuarioAutorizado(42, "Nome de teste", perfil),
                )
                self.buscar.assert_called_once_with("teste@example.org")

    def test_rejeita_usuario_desconhecido(self):
        self.buscar.return_value = None
        self.assertIsNone(autorizar_usuario(self.identidade))

    def test_rejeita_usuario_inativo(self):
        self.buscar.return_value = replace(self.cadastro, ativo=False)
        self.assertIsNone(autorizar_usuario(self.identidade))

    def test_rejeita_perfil_desconhecido(self):
        self.buscar.return_value = replace(self.cadastro, perfil="desconhecido")
        self.assertIsNone(autorizar_usuario(self.identidade))

    def test_aceita_subject_vinculado_a_conta(self):
        self.buscar.return_value = replace(self.cadastro, google_sub=self.identidade["sub"])
        self.assertIsNotNone(autorizar_usuario(self.identidade))

    def test_rejeita_subject_diferente_do_cadastro(self):
        self.buscar.return_value = replace(self.cadastro, google_sub="outro-subject")
        self.assertIsNone(autorizar_usuario(self.identidade))

    def test_propaga_falha_de_consulta(self):
        self.buscar.side_effect = ConsultaUsuarioErro
        with self.assertRaises(ConsultaUsuarioErro):
            autorizar_usuario(self.identidade)

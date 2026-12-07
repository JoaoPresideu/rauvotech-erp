import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from services import cadastros, compras, estoque, ordens_servico, vendas


class TestPaginacaoInterface(unittest.TestCase):
    def test_navegacao_consulta_apenas_a_pagina_destino_e_filtro_reinicia(self):
        casos = (
            (cadastros, "listar", "cadastros:7:clientes", 2,
             dict(nome="Cliente", ativo=True, documento=None, telefone=None, email=None)),
            (estoque, "listar_saldos", "estoque:7:Saldos", 1,
             dict(nome="Produto", sku="P", categoria="Teste", saldo=3, estoque_minimo=1, ativo=True)),
            (compras, "listar", "compras:7", 1, dict(situacao="pedido", fornecedor="Fornecedor")),
            (vendas, "listar", "vendas:7", 1, dict(situacao="pedido", cliente="Cliente")),
            (ordens_servico, "listar", "ordens-servico:7", 1,
             dict(situacao="aberta", cliente="Cliente", equipamento="PC", numero_serie=None)),
        )
        for servico, metodo, chave, indice_busca, dados in casos:
            modulo = servico.__name__.split(".")[-1]
            with self.subTest(modulo=modulo):
                registros = [dict(dados, id=indice) for indice in range(1, 31)]

                def listar(*args, deslocamento=0, **kwargs):
                    return registros[deslocamento:deslocamento + 26]

                with patch.object(servico, metodo, side_effect=listar) as consulta:
                    app = AppTest.from_string(
                        f"from modules.{modulo} import mostrar_{modulo}\n"
                        "from services.autorizacao import UsuarioAutorizado\n"
                        f"mostrar_{modulo}(UsuarioAutorizado(7, 'Teste', 'funcionario'))\n",
                        default_timeout=30,
                    ).run()
                    self.assertFalse(app.exception)
                    for botao, destino in (("proxima", 25), ("anterior", 0), ("proxima", 25)):
                        consulta.reset_mock()
                        app.button(key=f"{chave}:{botao}").click().run()
                        self.assertFalse(app.exception)
                        consulta.assert_called_once()
                        self.assertEqual(consulta.call_args.kwargs["deslocamento"], destino)
                        self.assertEqual(consulta.call_args.args[indice_busca], "")
                    consulta.reset_mock()
                    app.text_input(key=f"{chave}:busca").set_value("novo filtro").run()
                    self.assertFalse(app.exception)
                    consulta.assert_called_once()
                    self.assertEqual(consulta.call_args.kwargs["deslocamento"], 0)
                    self.assertEqual(consulta.call_args.args[indice_busca], "novo filtro")

import unittest
from decimal import Decimal
from unittest.mock import call, patch

from services import ordens_servico as os, vendas
from services.autorizacao import UsuarioAutorizado


class TestOrdensServico(unittest.TestCase):
    def setUp(self):
        self.gestor = UsuarioAutorizado(1, "Gestor", "gestor")
        self.funcionario = UsuarioAutorizado(2, "Funcionário", "funcionario")
        self.transacao = self.enterContext(patch.object(os, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.repositorio = self.enterContext(patch.object(os, "repositorio"))

    def test_perfis_aplicados_antes_do_banco(self):
        self.assertTrue(os.pode(self.funcionario))
        self.assertTrue(os.pode(UsuarioAutorizado(3, "Adm", "administrador"), gravar=True))
        for operacao, args in (
            (os.abrir, (1, "PC", "Problema")), (os.iniciar_diagnostico, (1,)),
            (os.salvar_diagnostico, (1, 0, 1, "Exame")), (os.enviar_orcamento, (1, 0, [])),
            (os.aprovar, (1,)), (os.conferir_conclusao, (1, {})), (os.concluir, (1, None)),
            (os.entregar, (1,)), (os.cancelar, (1, "aberta", "Motivo")),
        ):
            with self.subTest(operacao=operacao.__name__), self.assertRaisesRegex(os.OrdemServicoErro, "permissão"):
                operacao(self.funcionario, *args)
        with self.assertRaisesRegex(os.OrdemServicoErro, "permissão"):
            os.consultar({"perfil": "gestor"}, 1)
        self.transacao.assert_not_called()

    def test_cliente_e_textos_obrigatorios(self):
        for cliente, equipamento, problema, campo in (
            (None, "PC", "Falha", "cliente"), (1, " ", "Falha", "equipamento"), (1, "PC", "", "problema"),
        ):
            with self.subTest(campo=campo), self.assertRaisesRegex(os.OrdemServicoErro, campo):
                os.abrir(self.gestor, cliente, equipamento, problema)
        self.transacao.assert_not_called()
        with patch.object(os, "cliente_ativo", return_value=False) as ativo:
            with self.assertRaisesRegex(os.OrdemServicoErro, "cliente ativo"):
                os.abrir(self.gestor, 1, "PC", "Falha")
        ativo.assert_called_once_with(self.conexao, 1)
        self.repositorio.inserir.assert_not_called()

    def test_abertura_usa_identidade_sem_itens_ou_efeitos(self):
        self.repositorio.inserir.return_value = 8, "instante"
        with patch.object(os, "cliente_ativo", return_value=True):
            self.repositorio.tecnico_ativo.return_value = False
            with self.assertRaisesRegex(os.OrdemServicoErro, "técnico ativo"):
                os.abrir(self.gestor, 2, "PC", "Falha", tecnico_id=9)
            self.assertEqual(os.abrir(self.gestor, 2, " PC ", " Falha "), 8)
        self.repositorio.inserir.assert_called_once_with(self.conexao, 2, 1, None, "PC", None, "Falha")
        self.repositorio.registrar_evento.assert_called_once_with(self.conexao, 8, 1, None, "aberta", "instante")
        self.repositorio.inserir_itens.assert_not_called()
        self.repositorio.inserir_titulo.assert_not_called()

    def test_item_exclusividade_moeda_desconto_e_custo_explicito(self):
        item = os.validar_item(None, 2, 3, "19,90", "0", "5")
        self.assertEqual(item.total, Decimal("54.70"))
        self.assertEqual(item.custo_unitario, Decimal("0"))
        for args in ((1, 2, 1, "10", "1", "0"), (None, None, 1, "10", "1", "0"),
                     (1, None, True, "10", "1", "0"), (1, None, 0, "10", "1", "0"),
                     (1, None, 1, "10.001", "1", "0"), (1, None, 1, "10", "", "0"),
                     (None, 2, 1, "10", "", "0"), (1, None, 1, "10", "1", "11")):
            with self.subTest(args=args), self.assertRaises(os.OrdemServicoErro):
                os.validar_item(*args)

    def test_custo_reutiliza_criterio_de_vendas(self):
        with patch.object(vendas, "sugerir_custo", side_effect=[None, Decimal("12.59")]) as sugerir:
            self.assertIsNone(os.sugerir_custo(self.gestor, 2))
            self.assertEqual(os.sugerir_custo(self.gestor, 2), Decimal("12.59"))
            sugerir.assert_called_with(self.gestor, 2)

    def test_catalogos_inativos_impedem_gravacao_definitiva(self):
        self.repositorio.bloquear.return_value = {
            "id": 3, "situacao": "em_diagnostico", "revisao": 2, "tecnico_id": 1, "diagnostico": "Exame",
        }
        self.repositorio.itens.return_value = []
        self.repositorio.tecnico_ativo.return_value = True
        self.repositorio.servicos_ativos.return_value = False
        peca = os.validar_item(2, None, 1, "12", "9", "0")
        servico = os.validar_item(None, 4, 1, "12", "0", "0")
        with patch.object(os.estoque, "bloquear_produtos", return_value={2: False}):
            with self.assertRaisesRegex(os.OrdemServicoErro, "produtos ativos"):
                os.enviar_orcamento(self.gestor, 3, 2, [peca])
        with self.assertRaisesRegex(os.OrdemServicoErro, "serviços ativos"):
            os.enviar_orcamento(self.gestor, 3, 2, [servico])
        self.repositorio.inserir_itens.assert_not_called()

    def test_snapshot_de_consulta_inclui_historico_e_efeitos(self):
        self.repositorio.cabecalho.return_value = {"id": 2}
        self.repositorio.itens.return_value = [{"total": Decimal("12.50")}]
        ordem = os.consultar(self.funcionario, 2)
        self.conexao.execute.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        self.assertEqual(ordem["total"], Decimal("12.50"))
        for nome in ("historico", "movimentos", "titulos"):
            self.assertIs(ordem[nome], getattr(self.repositorio, nome).return_value)
            getattr(self.repositorio, nome).assert_called_once_with(self.conexao, 2)

    def _preparar_cancelamento(self, total):
        self.repositorio.bloquear.return_value = {"id": 3, "situacao": "concluida"}
        self.repositorio.itens.return_value = [{"id": 4, "produto_id": 2, "quantidade": 1, "total": Decimal(total)}]
        self.repositorio.movimentos.return_value = [
            {"id": 5, "estorno_de_id": None, "item_ordem_servico_id": 4, "produto_id": 2,
             "quantidade": 1, "tipo": "saida"},
        ]

    def test_cancelamento_recusa_titulos_inconsistentes_sem_estornar(self):
        esperado = {"tipo": "a_receber", "valor": Decimal("12.50"), "liquidado": Decimal("0")}
        casos = {
            "ausente": ("12.50", []),
            "duplicado": ("12.50", [esperado, esperado]),
            "valor divergente": ("12.50", [dict(esperado, valor=Decimal("12.49"))]),
            "tipo divergente": ("12.50", [dict(esperado, tipo="a_pagar")]),
            "título em OS gratuita": ("0", [esperado]),
        }
        for caso, (total, titulos) in casos.items():
            with self.subTest(caso=caso):
                self.repositorio.reset_mock()
                self._preparar_cancelamento(total)
                self.repositorio.titulos.return_value = titulos
                with (patch.object(os.estoque, "bloquear_produtos"),
                      patch.object(os.estoque, "estornar_movimento_comercial") as estornar,
                      self.assertRaisesRegex(os.OrdemServicoErro, "Revise o histórico financeiro")):
                    os.cancelar(self.gestor, 3, "concluida", "Revisão", confirmado=True, pecas_recuperadas=True)
                self.assertEqual(self.repositorio.mock_calls[-2:],
                                 [call.bloquear_titulos(self.conexao, 3), call.titulos(self.conexao, 3)])
                estornar.assert_not_called()
                self.repositorio.cancelar_titulos.assert_not_called()
                self.repositorio.transicionar.assert_not_called()

    def test_cancelamento_valida_liquidacao_e_mantem_os_cenarios_elegiveis(self):
        for total, titulos, bloqueado in (
            ("12.50", [{"tipo": "a_receber", "valor": Decimal("12.50"), "liquidado": Decimal("1")}], True),
            ("12.50", [{"tipo": "a_receber", "valor": Decimal("12.50"), "liquidado": Decimal("0")}], False),
            ("0", [], False),
        ):
            with self.subTest(total=total, bloqueado=bloqueado):
                self.repositorio.reset_mock()
                self._preparar_cancelamento(total)
                self.repositorio.titulos.return_value = titulos
                with (patch.object(os.estoque, "bloquear_produtos"),
                      patch.object(os.estoque, "estornar_movimento_comercial") as estornar):
                    args = (self.gestor, 3, "concluida", "Revisão")
                    if bloqueado:
                        with self.assertRaisesRegex(os.OrdemServicoErro, "recebimentos financeiros"):
                            os.cancelar(*args, confirmado=True, pecas_recuperadas=True)
                        estornar.assert_not_called()
                        self.repositorio.transicionar.assert_not_called()
                    else:
                        os.cancelar(*args, confirmado=True, pecas_recuperadas=True)
                        estornar.assert_called_once_with(self.conexao, self.gestor, 5, "Revisão")
                        self.repositorio.transicionar.assert_called_once_with(
                            self.conexao, 3, 1, "concluida", "cancelada", "Revisão",
                        )

    def test_cancelamento_recusa_historico_inconsistente_com_liquido_zero(self):
        self._preparar_cancelamento("12.50")
        self.repositorio.titulos.return_value = [
            {"tipo": "a_receber", "valor": Decimal("12.50"), "liquidado": Decimal("0"), "inconsistente": True},
        ]
        with (patch.object(os.estoque, "bloquear_produtos"),
              patch.object(os.estoque, "estornar_movimento_comercial") as estornar,
              self.assertRaisesRegex(os.OrdemServicoErro, "histórico financeiro inconsistente")):
            os.cancelar(self.gestor, 3, "concluida", "Revisão", confirmado=True, pecas_recuperadas=True)
        self.assertEqual(self.repositorio.mock_calls[-2:], [
            call.bloquear_titulos(self.conexao, 3), call.titulos(self.conexao, 3),
        ])
        estornar.assert_not_called()
        self.repositorio.cancelar_titulos.assert_not_called()
        self.repositorio.transicionar.assert_not_called()
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], os.OrdemServicoErro)

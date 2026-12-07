import unittest
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import call, patch

from psycopg import errors

from services import estoque, vendas
from services.autorizacao import UsuarioAutorizado


GESTOR = UsuarioAutorizado(7, "Gestor", "gestor")
PEDIDO_EM = datetime(2026, 12, 3, 12, tzinfo=UTC)
VENCIMENTO = date(2026, 12, 10)


def linha(id_=10, produto=3, quantidade=2, total="19"):
    return {"id": id_, "produto_id": produto, "quantidade": quantidade, "total": Decimal(total)}


def saida(id_=20, item=10, produto=3, quantidade=2):
    return {"id": id_, "item_venda_id": item, "produto_id": produto, "quantidade": quantidade,
            "estorno_de_id": None, "tipo": "saida", "item_compra_id": None, "item_ordem_servico_id": None,
            "usuario_id": 7, "responsavel": "Gestor"}


class TestVendas(unittest.TestCase):
    def setUp(self):
        self.transacao = self.enterContext(patch.object(vendas, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.repo = self.enterContext(patch.object(vendas, "repositorio"))
        self.repo.bloquear_venda.return_value = ("pedido", PEDIDO_EM)
        self.repo.cabecalho.return_value = {"situacao": "pedido", "pedido_em": PEDIDO_EM}
        self.repo.itens.return_value = [linha()]
        self.repo.movimentos.return_value = []
        self.repo.titulos.return_value = []
        self.bloquear = self.enterContext(patch.object(estoque, "bloquear_produtos", return_value={3: True}))
        self.baixa = self.enterContext(patch.object(estoque, "registrar_movimento_comercial"))
        self.estorno = self.enterContext(patch.object(estoque, "estornar_movimento_comercial"))
        self.posicao = self.enterContext(patch.object(vendas.estoque_db, "consultar_posicao", return_value=(4, 1)))

    def conferir(self, locais=None):
        return vendas.conferir_faturamento(GESTOR, 8, locais or {10: " a01 "})

    def faturar(self, conferencia=None, vencimento=VENCIMENTO):
        return vendas.faturar(GESTOR, 8, conferencia or self.conferir(), " NF-9 ", vencimento)

    def cancelar(self, situacao, confirmado=True):
        return vendas.cancelar(GESTOR, 8, situacao, " Correção ", confirmado=confirmado)

    def test_controle_de_acesso(self):
        funcionario = UsuarioAutorizado(4, "Funcionário", "funcionario")
        vendas.listar(funcionario)
        vendas.consultar(funcionario, 8)
        self.transacao.reset_mock()
        for funcao, argumentos in (
            (vendas.sugerir_custo, (3,)), (vendas.registrar, (None, [])), (vendas.confirmar_pedido, (8,)),
            (vendas.conferir_faturamento, (8, {})), (vendas.faturar, (8, None)), (vendas.cancelar, (8, "pedido", "")),
        ):
            with self.subTest(funcao=funcao), self.assertRaisesRegex(vendas.VendaErro, "permissão"):
                funcao(funcionario, *argumentos)
        with self.assertRaises(vendas.VendaErro):
            vendas.consultar(None, 8)
        self.transacao.assert_not_called()

    def test_limites_e_custo_explicito(self):
        for argumentos in (
            (0, 1, "1", "1", "0"), (1, 0, "1", "1", "0"), (1, True, "1", "1", "0"),
            (1, 2**31, "1", "1", "0"), (1, 1, "1", "", "0"), (1, 1, "1.001", "1", "0"),
            (1, 1, "1", "NaN", "0"), (1, 1, "1", "1000000000000", "0"), (1, 1, "1", "1", "1.01"),
        ):
            with self.subTest(argumentos=argumentos), self.assertRaises(vendas.VendaErro):
                vendas.validar_item(*argumentos)
        with self.assertRaises(vendas.VendaErro):
            vendas.registrar(GESTOR, None, [])

    def test_orcamento_anonimo_multiplos_itens_sem_efeitos(self):
        itens = [vendas.validar_item(3, 2, "10,00", "3", "1,00"), vendas.validar_item(4, 1, "5", "0", "0")]
        self.bloquear.return_value = {3: True, 4: True}
        self.repo.inserir.return_value = 8
        self.assertEqual(vendas.registrar(GESTOR, None, itens), 8)
        self.assertEqual(sum(i.total for i in itens), Decimal("24.00"))
        self.repo.cliente_ativo.assert_not_called()
        self.repo.inserir.assert_called_once_with(self.conexao, None, 7, itens)
        self.baixa.assert_not_called()
        self.repo.inserir_titulo.assert_not_called()

    def test_cliente_identificado_e_produtos_ativos(self):
        itens = [vendas.validar_item(3, 2, "10", "1", "0")]
        self.repo.cliente_ativo.return_value = False
        with self.assertRaisesRegex(vendas.VendaErro, "cliente ativo"):
            vendas.registrar(GESTOR, 2, itens)
        self.repo.cliente_ativo.return_value = True
        vendas.registrar(GESTOR, 2, itens)
        self.repo.inserir.assert_called_once_with(self.conexao, 2, 7, itens)
        self.bloquear.return_value = {3: False}
        with self.assertRaisesRegex(vendas.VendaErro, "produtos ativos"):
            vendas.registrar(GESTOR, 2, itens)
        with self.assertRaisesRegex(vendas.VendaErro, "produtos ativos"):
            self.faturar()

    def test_sugestao_liquida_arredondada_e_ausencia(self):
        self.repo.ultima_aquisicao.side_effect = [(Decimal("14.49"), 2), None]
        self.assertEqual(vendas.sugerir_custo(GESTOR, 3), Decimal("7.25"))
        self.assertIsNone(vendas.sugerir_custo(GESTOR, 3))
        self.repo.ultima_aquisicao.assert_called_with(self.conexao, 3)

    def test_confirmar_pedido_e_rejeitar_duplicidade(self):
        self.repo.bloquear_venda.return_value = ("orcamento", None)
        vendas.confirmar_pedido(GESTOR, 8)
        self.repo.bloquear_venda.return_value = ("pedido", PEDIDO_EM)
        with self.assertRaisesRegex(vendas.VendaErro, "situação atual"):
            vendas.confirmar_pedido(GESTOR, 8)
        self.repo.confirmar_pedido.assert_called_once_with(self.conexao, 8)
        self.baixa.assert_not_called()
        self.repo.inserir_titulo.assert_not_called()

    def test_faturamento_integral_com_titulo_e_mesma_conexao(self):
        self.repo.itens.return_value = [linha(), linha(11, 4, 1, "5.50")]
        self.bloquear.return_value = {3: True, 4: True}
        conferencia = self.conferir({10: "a01", 11: "B05"})
        self.assertEqual(self.faturar(conferencia), Decimal("24.50"))
        self.bloquear.assert_called_once_with(self.conexao, [3, 4])
        self.assertEqual([c.args[2:] for c in self.baixa.call_args_list],
                         [("venda", 10, 3, "A01", 2), ("venda", 11, 4, "B05", 1)])
        self.repo.inserir_titulo.assert_called_once_with(self.conexao, 8, 7, Decimal("24.50"),
                                                       datetime.combine(VENCIMENTO, datetime.min.time(), vendas.FUSO))
        self.repo.faturar.assert_called_once_with(self.conexao, 8, "NF-9")

    def test_agregacao_impede_faturar_com_saldo_insuficiente(self):
        self.repo.itens.return_value = [linha(), linha(11, 3, 3)]
        conferencia = self.conferir({10: "A01", 11: "a01"})
        self.assertEqual([(p.quantidade, p.saldo) for p in conferencia.posicoes], [(5, 4)])
        with self.assertRaisesRegex(vendas.VendaErro, "Saldo insuficiente"):
            self.faturar(conferencia)
        self.baixa.assert_not_called()
        self.repo.inserir_titulo.assert_not_called()

    def test_revisao_desatualizada_e_faturamento_duplicado(self):
        conferencia = self.conferir()
        self.posicao.return_value = (4, 2)
        with self.assertRaisesRegex(vendas.VendaErro, "estoque mudou"):
            self.faturar(conferencia)
        for situacao in ("faturada", "cancelada"):
            self.repo.bloquear_venda.return_value = (situacao, PEDIDO_EM)
            with self.assertRaisesRegex(vendas.VendaErro, "situação atual"):
                self.faturar(conferencia)
        self.baixa.assert_not_called()

    def test_vencimento_e_limite_de_titulo_e_total_zero(self):
        with self.assertRaisesRegex(vendas.VendaErro, "vencimento"):
            self.faturar(vencimento=None)
        self.repo.itens.return_value = [linha(total="1000000000000")]
        with self.assertRaisesRegex(vendas.VendaErro, "limite"):
            self.faturar()
        self.repo.itens.return_value = [linha(total="0")]
        self.assertEqual(self.faturar(vencimento=None), 0)
        self.baixa.assert_called_once()
        self.repo.inserir_titulo.assert_not_called()
        self.repo.faturar.assert_called_once()

    def test_falhas_propagadas_para_rollback(self):
        conferencia = self.conferir()
        self.baixa.side_effect = estoque.EstoqueErro("Falha de estoque")
        with self.assertRaisesRegex(vendas.VendaErro, "Falha de estoque"):
            self.faturar(conferencia)
        self.repo.inserir_titulo.assert_not_called()
        self.baixa.side_effect = None
        self.repo.inserir_titulo.side_effect = errors.CheckViolation("detalhe interno")
        with self.assertRaisesRegex(vendas.VendaErro, "Não foi possível"):
            self.faturar(conferencia)
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], errors.CheckViolation)
        self.repo.faturar.assert_not_called()

    def test_cancelar_orcamento_e_pedido_sem_efeitos(self):
        for situacao in ("orcamento", "pedido"):
            self.repo.bloquear_venda.return_value = (situacao, PEDIDO_EM)
            self.cancelar(situacao)
        self.estorno.assert_not_called()
        self.repo.cancelar_titulos.assert_not_called()
        self.repo.cancelar.assert_called_with(self.conexao, 8, 7, "Correção")
        self.repo.bloquear_venda.return_value = ("cancelada", PEDIDO_EM)
        with self.assertRaisesRegex(vendas.VendaErro, "situação atual"):
            self.cancelar("pedido")

    def test_cancelar_faturada_exige_confirmacao_e_regularizacao_financeira(self):
        self.repo.bloquear_venda.return_value = ("faturada", PEDIDO_EM)
        self.repo.movimentos.return_value = [saida()]
        self.repo.titulos.return_value = [{"liquidado": Decimal("19")}]
        with self.assertRaisesRegex(vendas.VendaErro, "Confirme"):
            self.cancelar("faturada", confirmado=False)
        with self.assertRaisesRegex(vendas.VendaErro, "recebimentos financeiros sem estorno"):
            self.cancelar("faturada")
        self.estorno.assert_not_called()
        self.repo.titulos.return_value = [{"liquidado": Decimal("0")}]
        self.cancelar("faturada")
        self.repo.bloquear_titulos.assert_called_with(self.conexao, 8)
        self.estorno.assert_called_once_with(self.conexao, GESTOR, 20, "Correção")
        self.repo.cancelar_titulos.assert_called_once_with(self.conexao, 8, 7, "Correção")
        self.repo.cancelar.assert_called_once_with(self.conexao, 8, 7, "Correção")

    def test_historico_consistente_e_origem_incompativel(self):
        self.repo.movimentos.return_value = [saida(), dict(saida(), id=21, tipo="entrada", estorno_de_id=20)]
        detalhe = vendas.consultar(GESTOR, 8)
        self.assertEqual(detalhe["responsavel_faturamento"], "Gestor")
        self.assertEqual(len(detalhe["movimentos"]), 2)
        self.conexao.execute.assert_called_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        self.repo.bloquear_venda.return_value = ("faturada", PEDIDO_EM)
        self.repo.movimentos.return_value = [saida(quantidade=1)]
        with self.assertRaisesRegex(vendas.VendaErro, "incompatível"):
            self.cancelar("faturada")
        self.estorno.assert_not_called()

    def test_cancelamento_recusa_historico_inconsistente_com_liquido_zero(self):
        self.repo.bloquear_venda.return_value = ("faturada", PEDIDO_EM)
        self.repo.movimentos.return_value = [saida()]
        self.repo.titulos.return_value = [{"liquidado": Decimal("0"), "inconsistente": True}]
        with self.assertRaisesRegex(vendas.VendaErro, "histórico financeiro inconsistente"):
            self.cancelar("faturada")
        self.assertEqual(self.repo.mock_calls[-2:], [
            call.bloquear_titulos(self.conexao, 8), call.titulos(self.conexao, 8),
        ])
        self.estorno.assert_not_called()
        self.repo.cancelar_titulos.assert_not_called()
        self.repo.cancelar.assert_not_called()
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], vendas.VendaErro)

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import call, patch

from psycopg import errors

from services import compras, estoque
from services.autorizacao import UsuarioAutorizado


GESTOR = UsuarioAutorizado(7, "Gestor", "gestor")
VENCIMENTO = date(2026, 12, 10)


def item(id_=10, produto=3, quantidade=3, custo="10", desconto="1"):
    return dict(id=id_, produto_id=produto, quantidade=quantidade, custo_unitario=Decimal(custo),
                desconto=Decimal(desconto), total=Decimal(quantidade) * Decimal(custo) - Decimal(desconto))


def movimento(id_=11, quantidade=1, origem=None):
    return dict(id=id_, item_compra_id=10 if origem is None else None, produto_id=3, localizacao="A01",
                quantidade=quantidade, estorno_de_id=origem, tipo="entrada" if origem is None else "saida",
                item_venda_id=None, item_ordem_servico_id=None)


class TestCompras(unittest.TestCase):
    def setUp(self):
        self.transacao = self.enterContext(patch.object(compras, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.repo = self.enterContext(patch.object(compras, "repositorio"))
        self.repo.bloquear_compra.return_value = ("pedido",)
        self.repo.itens.side_effect = lambda *_: [item()]
        self.repo.movimentos.return_value = []
        self.repo.titulos.return_value = []
        self.bloquear = self.enterContext(patch.object(estoque, "bloquear_produtos", return_value={3: True}))
        self.entrada = self.enterContext(patch.object(estoque, "registrar_movimento_comercial"))
        self.estorno = self.enterContext(patch.object(estoque, "estornar_movimento_comercial"))

    def receber(self, qtd=1, revisao=0, vencimento=VENCIMENTO):
        return compras.receber(GESTOR, 8, revisao, {10: qtd}, " a01 ", vencimento)

    def cancelar(self, revisao=0, confirmado=True):
        return compras.cancelar(GESTOR, 8, revisao, "Correção", confirmado=confirmado)

    def test_perfis(self):
        funcionario = UsuarioAutorizado(9, "Funcionário", "funcionario")
        compras.listar(funcionario)
        self.repo.listar.assert_called_once()
        self.transacao.reset_mock()
        for operacao, argumentos in (
            (compras.registrar, (8, [])),
            (compras.receber, (8, 0, {10: 1}, "A01")),
            (compras.cancelar, (8, 0, "motivo")),
            (compras.consultar, (8,)),
        ):
            usuario = None if operacao is compras.consultar else funcionario
            with self.subTest(operacao=operacao.__name__), self.assertRaisesRegex(compras.CompraErro, "permissão"):
                operacao(usuario, *argumentos)
        self.transacao.assert_not_called()
        self.assertTrue(compras.pode(UsuarioAutorizado(1, "Admin", "administrador"), gravar=True))

    def test_validacao_numerica_e_pedido_vazio(self):
        for args in [
            (True, 1, "1", "0"), (0, 1, "1", "0"), (1, 0, "1", "0"),
            (1, 2**31, "1", "0"), (1, 1.5, "1", "0"), (1, 1, "NaN", "0"),
            (1, 1, "1000000000000", "0"), (1, 1, "1.001", "0"), (1, 1, "1", "1.01"),
            (1, 1, "-1", "0"),
        ]:
            with self.subTest(args=args), self.assertRaises(compras.CompraErro):
                compras.validar_item(*args)
        with self.assertRaises(compras.CompraErro):
            compras.registrar(GESTOR, 5, [])
        self.transacao.assert_not_called()

    def test_registrar_varios_itens_sem_estoque_ou_financeiro(self):
        itens = [compras.validar_item(3, 3, "10,00", "1"), compras.validar_item(4, 1, "5", "0")]
        self.bloquear.return_value = {3: True, 4: True}
        self.repo.inserir.return_value = 8
        self.assertEqual(compras.registrar(GESTOR, 5, itens, " NF-01 "), 8)
        self.assertEqual(sum(i.total for i in itens), Decimal("34"))
        self.repo.inserir.assert_called_once_with(self.conexao, 5, 7, "NF-01", itens)
        self.entrada.assert_not_called()
        self.repo.inserir_titulo.assert_not_called()

    def test_fornecedor_e_produto_precisam_estar_ativos(self):
        itens = [compras.validar_item(3, 1, "10", "0")]
        self.repo.fornecedor_ativo.return_value = False
        with self.assertRaisesRegex(compras.CompraErro, "fornecedor ativo"):
            compras.registrar(GESTOR, 5, itens)
        self.bloquear.assert_not_called()
        self.repo.fornecedor_ativo.return_value = True
        self.bloquear.return_value = {3: False}
        with self.assertRaisesRegex(compras.CompraErro, "produtos ativos"):
            compras.registrar(GESTOR, 5, itens)
        with self.assertRaisesRegex(compras.CompraErro, "produtos ativos"):
            self.receber()
        self.repo.inserir.assert_not_called()
        self.entrada.assert_not_called()

    def test_recebimentos_parciais_e_integral_distribuem_centavos(self):
        valores = []
        for revisao in range(3):
            self.repo.movimentos.return_value = [movimento(11 + i) for i in range(revisao)]
            valores.append(self.receber(revisao=revisao))
            self.repo.atualizar_recebimento.assert_called_with(self.conexao, 8, revisao == 2)
            self.repo.inserir_titulo.assert_called_with(self.conexao, 8, 7, valores[-1],
                                                       compras._data(VENCIMENTO, "vencimento"))
        self.assertEqual(valores, [Decimal("9.67"), Decimal("9.66"), Decimal("9.67")])
        self.assertEqual(sum(valores), Decimal("29"))
        self.entrada.assert_called_with(self.conexao, GESTOR, "compra", 10, 3, "A01", 1)
        self.bloquear.assert_called_with(self.conexao, [3])

    def test_quantidade_excedente_reenvio_e_vinculo_invalido(self):
        self.repo.movimentos.return_value = [movimento()]
        with self.assertRaisesRegex(compras.CompraErro, "histórico mudou"):
            self.receber()
        with self.assertRaisesRegex(compras.CompraErro, "pendente"):
            self.receber(qtd=3, revisao=1)
        with self.assertRaisesRegex(compras.CompraErro, "itens desta compra"):
            compras.receber(GESTOR, 8, 1, {99: 1}, "A01", VENCIMENTO)
        self.entrada.assert_not_called()

    def test_compra_cancelada_ou_recebida_bloqueia_recebimento(self):
        for situacao in ("cancelada", "recebida"):
            self.repo.bloquear_compra.return_value = (situacao,)
            with self.assertRaisesRegex(compras.CompraErro, "situação"):
                self.receber()
        self.entrada.assert_not_called()

    def test_vencimento_so_para_titulo_positivo_e_limite(self):
        with self.assertRaisesRegex(compras.CompraErro, "vencimento"):
            self.receber(vencimento=None)
        self.repo.itens.side_effect = lambda *_: [item(custo=str(compras.MAX_VALOR), desconto="0")]
        with self.assertRaisesRegex(compras.CompraErro, "limite de um título"):
            self.receber(qtd=2)
        self.repo.itens.side_effect = lambda *_: [item(custo="0", desconto="0")]
        self.assertEqual(self.receber(vencimento=None), 0)
        self.repo.inserir_titulo.assert_not_called()
        self.entrada.assert_called_once()

    def test_estoque_e_financeiro_abortam_a_transacao(self):
        self.entrada.side_effect = estoque.EstoqueErro("Falha de estoque")
        with self.assertRaisesRegex(compras.CompraErro, "Falha de estoque"):
            self.receber()
        self.repo.inserir_titulo.assert_not_called()
        self.entrada.side_effect = None
        self.repo.inserir_titulo.side_effect = errors.CheckViolation("detalhe interno")
        with self.assertRaisesRegex(compras.CompraErro, "Consulte os pedidos e o histórico"):
            self.receber()
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], errors.CheckViolation)
        self.repo.atualizar_recebimento.assert_not_called()

    def test_consulta_preserva_movimentos_e_calcula_pendencia_liquida(self):
        self.repo.cabecalho.return_value = {"id": 8, "fornecedor_ativo": False}
        self.repo.movimentos.return_value = [movimento(11), movimento(12, 1, 11), movimento(13, 2)]
        compra = compras.consultar(GESTOR, 8)
        self.assertFalse(compra["fornecedor_ativo"])
        self.assertEqual(compra["revisao"], 3)
        self.assertEqual(compra["itens"][0]["recebida"], 2)
        self.assertEqual(compra["itens"][0]["pendente"], 1)
        self.assertEqual(len(compra["movimentos"]), 3)
        self.assertEqual(compra["total"], Decimal("29"))

    def test_cancelamento_sem_recebimento_exige_confirmacao(self):
        with self.assertRaisesRegex(compras.CompraErro, "Confirme"):
            self.cancelar(confirmado=False)
        self.cancelar()
        self.estorno.assert_not_called()
        self.repo.cancelar.assert_called_once_with(self.conexao, 8, 7, "Correção")

    def test_cancelamento_estorna_somente_movimentos_abertos(self):
        self.repo.movimentos.return_value = [movimento(11), movimento(12, 1, 11), movimento(13)]
        self.repo.titulos.return_value = [{"liquidado": Decimal("0")}]
        self.cancelar(revisao=3)
        self.estorno.assert_called_once_with(self.conexao, GESTOR, 13, "Correção")
        self.repo.bloquear_titulos.assert_called_once_with(self.conexao, 8)
        self.repo.cancelar.assert_called_once()

    def test_cancelamento_bloqueia_pagamento_e_saldo_insuficiente(self):
        self.repo.movimentos.return_value = [movimento()]
        self.repo.titulos.return_value = [{"liquidado": Decimal("0.01")}]
        with self.assertRaisesRegex(compras.CompraErro, "pagamentos sem estorno"):
            self.cancelar(revisao=1)
        self.estorno.assert_not_called()
        self.repo.titulos.return_value = []
        self.estorno.side_effect = estoque.EstoqueErro("saldo negativo")
        with self.assertRaisesRegex(compras.CompraErro, "saldo negativo"):
            self.cancelar(revisao=1)
        self.repo.cancelar.assert_not_called()

    def test_cancelamento_sem_migracao_tem_erro_publico_e_rollback(self):
        self.repo.cancelar.side_effect = errors.UndefinedColumn("detalhe interno")
        with self.assertRaisesRegex(compras.CompraErro, "migração de auditoria"):
            self.cancelar()
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], compras.CompraErro)

    def test_cancelamento_recusa_historico_inconsistente_com_liquido_zero(self):
        self.repo.movimentos.return_value = [movimento()]
        self.repo.titulos.return_value = [{"liquidado": Decimal("0"), "inconsistente": True}]
        with self.assertRaisesRegex(compras.CompraErro, "histórico financeiro inconsistente"):
            self.cancelar(revisao=1)
        self.assertEqual(self.repo.mock_calls[-2:], [
            call.bloquear_titulos(self.conexao, 8), call.titulos(self.conexao, 8),
        ])
        self.estorno.assert_not_called()
        self.repo.cancelar.assert_not_called()
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], compras.CompraErro)

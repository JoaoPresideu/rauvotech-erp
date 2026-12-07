import unittest
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import patch

from psycopg import errors

from services import financeiro as fin
from services.autorizacao import UsuarioAutorizado


DIA = date(2026, 12, 4)


class TestFinanceiro(unittest.TestCase):
    def setUp(self):
        self.gestor = UsuarioAutorizado(2, "Gestor", "gestor")
        self.funcionario = UsuarioAutorizado(3, "Funcionário", "funcionario")
        self.repo = self.enterContext(patch.object(fin, "repositorio"))
        self.transacao = self.enterContext(patch.object(fin, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.titulo = dict(
            id=4, valor=Decimal("100"), pendente=Decimal("100"), liquidado=Decimal("0"),
            origem="avulso", cancelado_em=None, situacao="aberto", revisao=0,
            vencimento_em=datetime(2026, 12, 5, 2, 59, tzinfo=UTC),
        )
        self.repo.consultar.return_value = self.titulo
        self.repo.bloquear.return_value = True
        self.repo.titulo_do_movimento.return_value = 4
        self.repo.movimento.return_value = dict(
            id=8, lancamento_id=4, valor=Decimal("20"), meio="PIX", natureza="liquidacao", estornado_por=None,
        )

    def liquidar(self, valor="20", revisao=0):
        return fin.liquidar(self.gestor, 4, valor, "PIX", revisao, confirmado=True)

    def estornar(self):
        return fin.estornar(self.gestor, 8, "Correção", confirmado=True)

    def cancelar(self):
        return fin.cancelar(self.gestor, 4, "Correção", confirmado=True)

    def test_autorizacao_validada_antes_da_conexao(self):
        for usuario in (None, object(), self.funcionario, UsuarioAutorizado(True, "Inválido", "administrador")):
            with self.subTest(usuario=usuario), self.assertRaisesRegex(fin.FinanceiroErro, "permissão"):
                fin.criar(usuario, "a_receber", "Receita", "10", DIA, DIA)
        with self.assertRaises(fin.FinanceiroErro):
            fin.consultar(UsuarioAutorizado(8, "Inválido", "outro"), 4)
        self.transacao.assert_not_called()
        self.assertIs(fin.consultar(self.funcionario, 4), self.titulo)
        self.assertTrue(fin.pode(UsuarioAutorizado(9, "Admin", "administrador"), gravar=True))

    def test_criacao_sem_contraparte_ou_movimento(self):
        self.repo.inserir_titulo.return_value = 4
        self.assertEqual(fin.criar(self.gestor, "a_pagar", " Aluguel ", "10,25", DIA, DIA, confirmado=True), 4)
        self.repo.inserir_titulo.assert_called_once_with(
            self.conexao, 2, "a_pagar", "Aluguel", Decimal("10.25"), fin._data(DIA), fin._data(DIA), None, None,
        )
        self.repo.inserir_movimento.assert_not_called()

    def test_contraparte_compativel_e_ativa_na_transacao(self):
        with self.assertRaisesRegex(fin.FinanceiroErro, "cliente para"):
            fin.criar(self.gestor, "a_pagar", "Aluguel", 10, DIA, DIA, cliente=1, confirmado=True)
        with patch.object(fin.vendas, "cliente_ativo", return_value=False) as cliente:
            with self.assertRaisesRegex(fin.FinanceiroErro, "cliente ativo"):
                fin.criar(self.gestor, "a_receber", "Receita", 10, DIA, DIA, cliente=1, confirmado=True)
            cliente.assert_called_once_with(self.conexao, 1)
        self.repo.inserir_titulo.assert_not_called()
        with patch.object(fin.compras, "fornecedor_ativo", return_value=True) as fornecedor:
            fin.criar(self.gestor, "a_pagar", "Aluguel", 10, DIA, DIA, fornecedor=1, confirmado=True)
            fornecedor.assert_called_once_with(self.conexao, 1)
        self.assertEqual(self.repo.inserir_titulo.call_args.args[-2:], (None, 1))

    def test_valores_invalidos(self):
        for valor in (0, -1, "0,00", "0,001", "1e2", True, 1.5, Decimal("NaN"), Decimal("Infinity"), "1000000000000"):
            with self.subTest(valor=valor), self.assertRaises(fin.FinanceiroErro):
                self.liquidar(valor)
        self.transacao.assert_not_called()

    def test_criacao_exige_confirmacao_e_aceita_novos_titulos_identicos(self):
        campos = (self.gestor, "a_pagar", "Aluguel", "10", DIA, DIA)
        with self.assertRaisesRegex(fin.FinanceiroErro, "Confirme"):
            fin.criar(*campos)
        self.transacao.assert_not_called()
        self.repo.inserir_titulo.side_effect = (4, 5)
        self.assertEqual(fin.criar(*campos, confirmado=True), 4)
        self.assertEqual(fin.criar(*campos, confirmado=True), 5)

    def test_criacao_com_resultado_incerto_orienta_consulta(self):
        self.transacao.return_value.__exit__.side_effect = errors.OperationalError("conexão interrompida no commit")
        with self.assertRaisesRegex(fin.FinanceiroErro, "Consulte os lançamentos"):
            fin.criar(self.gestor, "a_receber", "Receita", "10", DIA, DIA, confirmado=True)
        self.repo.inserir_titulo.assert_called_once()

    def test_detalhe_usa_um_snapshot_para_titulo_e_pagina_do_historico(self):
        com_estorno = {"id": 8, "estornado_por": 10}
        self.repo.listar_movimentos.return_value = [com_estorno]
        self.titulo["revisao"] = 10

        with self.assertRaisesRegex(fin.FinanceiroErro, "permissão"):
            fin.consultar_detalhe(None, 4)
        self.transacao.assert_not_called()
        titulo, movimentos = fin.consultar_detalhe(self.funcionario, 4, limite=26, deslocamento=25)

        self.transacao.assert_called_once_with()
        self.conexao.execute.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        self.repo.consultar.assert_called_once_with(self.conexao, 4)
        conexao, filtros, limite, deslocamento = self.repo.listar_movimentos.call_args.args
        self.assertIs(conexao, self.conexao)
        self.assertEqual((filtros["id"], limite, deslocamento), (4, 26, 25))
        self.assertEqual(titulo["revisao"], 10)
        self.assertEqual(movimentos, [com_estorno])

    def test_liquidacao_parcial_e_integral_apos_bloqueio(self):
        self.liquidar("20,50")
        self.conexao.execute.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        self.assertEqual([c[0] for c in self.repo.mock_calls], ["bloquear", "consultar", "inserir_movimento"])
        self.repo.inserir_movimento.assert_called_once_with(self.conexao, 4, 2, "liquidacao", Decimal("20.50"), "PIX")
        self.titulo.update(revisao=8, liquidado=Decimal("20.50"), pendente=Decimal("79.50"), situacao="parcial")
        self.liquidar("79,50", revisao=8)
        self.assertEqual(self.repo.inserir_movimento.call_args.args[4], Decimal("79.50"))

    def test_submissao_repetida_mesmo_com_saldo(self):
        self.liquidar()
        self.titulo.update(revisao=8, liquidado=20, pendente=80, situacao="parcial")
        with self.assertRaisesRegex(fin.FinanceiroErro, "histórico mudou"):
            self.liquidar()
        self.assertEqual(self.repo.inserir_movimento.call_count, 1)

    def test_nao_grava_quando_o_bloqueio_nao_encontrou_titulo(self):
        self.repo.bloquear.return_value = False
        with self.assertRaisesRegex(fin.FinanceiroErro, "não encontrado"):
            self.liquidar()
        self.repo.consultar.assert_not_called()
        self.repo.inserir_movimento.assert_not_called()

    def test_liquidacao_bloqueada(self):
        with self.assertRaisesRegex(fin.FinanceiroErro, "excede"):
            self.liquidar("100,01")
        self.titulo.update(situacao="liquidado", liquidado=100, pendente=0)
        with self.assertRaisesRegex(fin.FinanceiroErro, "integralmente"):
            self.liquidar()
        self.titulo.update(situacao="cancelado", cancelado_em=datetime.now(UTC), liquidado=0)
        with self.assertRaisesRegex(fin.FinanceiroErro, "cancelado"):
            self.liquidar()
        self.repo.inserir_movimento.assert_not_called()

    def test_historico_inconsistente_bloqueia_todas_as_gravacoes(self):
        for saldo, situacao in ((-1, "aberto"), (101, "parcial"), (20, "inconsistente")):
            self.titulo.update(liquidado=saldo, situacao=situacao)
            for operacao in (self.liquidar, self.estornar, self.cancelar):
                with self.subTest(saldo=saldo, operacao=operacao), self.assertRaisesRegex(fin.FinanceiroErro, "inconsistente"):
                    operacao()
        self.repo.inserir_movimento.assert_not_called()
        self.repo.cancelar.assert_not_called()

    def test_estorno_integral_rele_o_original_apos_bloquear(self):
        self.titulo.update(liquidado=25, pendente=75)
        self.estornar()
        self.assertEqual([c[0] for c in self.repo.mock_calls],
                         ["titulo_do_movimento", "bloquear", "consultar", "movimento", "inserir_movimento"])
        self.repo.inserir_movimento.assert_called_once_with(self.conexao, 4, 2, "estorno", Decimal("20"), "PIX", "Correção", 8)

    def test_estorno_duplicado_de_estorno_ou_acima_do_liquidado(self):
        self.titulo.update(liquidado=19)
        with self.assertRaisesRegex(fin.FinanceiroErro, "excede"):
            self.estornar()
        self.repo.movimento.return_value.update(estornado_por=9)
        with self.assertRaisesRegex(fin.FinanceiroErro, "já foi estornada"):
            self.estornar()
        self.repo.movimento.return_value.update(natureza="estorno")
        with self.assertRaisesRegex(fin.FinanceiroErro, "Selecione uma liquidação"):
            self.estornar()
        self.repo.inserir_movimento.assert_not_called()

    def test_cancelamento_com_auditoria_e_restricoes(self):
        self.titulo.update(origem="venda")
        with self.assertRaisesRegex(fin.FinanceiroErro, "módulo Vendas"):
            self.cancelar()
        self.titulo.update(origem="avulso", liquidado=20)
        with self.assertRaisesRegex(fin.FinanceiroErro, "Estorne"):
            self.cancelar()
        self.titulo.update(liquidado=0, revisao=9)
        self.cancelar()
        self.repo.cancelar.assert_called_once_with(self.conexao, 4, 2, "Correção")

    def test_confirmacoes_e_justificativas_obrigatorias(self):
        for operacao in (
            lambda: fin.liquidar(self.gestor, 4, "1", "PIX", 0),
            lambda: fin.estornar(self.gestor, 8, "Correção"),
            lambda: fin.estornar(self.gestor, 8, " ", confirmado=True),
            lambda: fin.cancelar(self.gestor, 4, "Correção"),
        ):
            with self.assertRaises(fin.FinanceiroErro):
                operacao()
        self.transacao.assert_not_called()

    def test_vencimentos_e_situacoes_no_calendario_de_fortaleza(self):
        for situacao, pendente, dia, esperado in (
            ("aberto", 100, date(2026, 12, 3), "A vencer"),
            ("parcial", 80, DIA, "Vence hoje"),
            ("aberto", 100, date(2026, 12, 5), "Vencido"),
            ("liquidado", 0, date(2026, 12, 5), None),
            ("cancelado", 0, date(2026, 12, 5), None),
        ):
            self.titulo.update(situacao=situacao, pendente=pendente)
            with self.subTest(situacao=situacao, dia=dia), patch.object(fin, "hoje", return_value=dia):
                self.assertEqual(fin.consultar(self.funcionario, 4)["vencimento"], esperado)

    def test_filtros_paginados_e_limites_do_periodo(self):
        self.repo.listar.return_value = [self.titulo]
        fin.listar(self.funcionario, descricao=" Teste ", vencimento=(DIA, DIA), situacao="cancelado", deslocamento=25)
        _, filtros, limite, deslocamento = self.repo.listar.call_args.args
        self.assertEqual((limite, deslocamento), (26, 25))
        self.assertEqual(filtros["descricao"], "Teste")
        self.assertTrue(filtros["cancelados"])
        self.assertEqual(filtros["vencimento_fim"].astimezone(UTC), datetime(2026, 12, 5, 3, tzinfo=UTC))
        fin.listar_movimentos(self.funcionario, id=4, natureza="estorno", busca="teste", limite=2)
        self.assertEqual(self.repo.listar_movimentos.call_args.args[1]["natureza"], "estorno")
        self.assertEqual(self.repo.listar_movimentos.call_args.args[-2:], (2, 0))

    def test_resumo_usa_snapshot_e_calcula_saldos(self):
        self.repo.posicao.return_value = [{"tipo": "a_pagar", "aberto": 30, "vencido": 25, "inconsistentes": 0}]
        self.repo.competencia.return_value = [{"tipo": "a_pagar", "bruto": 150, "cancelado": 75, "liquido": 75}]
        caixa = dict(anterior=100, recebimentos_brutos=40, estornos_recebimentos=50, pagamentos_brutos=35, estornos_pagamentos=7)
        self.repo.fluxo.return_value = caixa.copy(), [dict(caixa, dia=DIA)]
        resumo = fin.resumo(self.funcionario, DIA, DIA)
        self.transacao.assert_called_once_with()
        self.conexao.execute.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        self.assertIs(self.repo.fluxo.call_args.args[0], self.conexao)
        self.assertEqual(self.repo.fluxo.call_args.kwargs, {"com_diario": True})
        self.assertEqual(resumo["competencia"]["a_pagar"]["liquido"], 75)
        self.assertEqual(resumo["caixa"]["recebimentos_liquidos"], -10)
        self.assertEqual(resumo["caixa"]["pagamentos_liquidos"], 28)
        self.assertEqual(resumo["dias"][0]["saldo_periodo"], -38)
        self.assertEqual((resumo["caixa"]["saldo_inicial"], resumo["caixa"]["saldo_final"]), (100, 62))

    def test_falha_chega_ao_contexto_transacional(self):
        falha = errors.CheckViolation("detalhe privado")
        self.repo.inserir_movimento.side_effect = falha
        with self.assertRaisesRegex(fin.FinanceiroErro, "Não foi possível"):
            self.liquidar()
        contexto = self.transacao.return_value
        self.assertIs(contexto.__exit__.call_args.args[1], falha)

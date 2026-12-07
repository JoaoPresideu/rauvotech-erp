import unittest
from unittest.mock import patch

from psycopg import errors

from services import estoque
from services.autorizacao import UsuarioAutorizado


class TestEstoque(unittest.TestCase):
    def setUp(self):
        self.gestor = UsuarioAutorizado(7, "Gestor", "gestor")
        self.funcionario = UsuarioAutorizado(8, "Funcionário", "funcionario")
        self.transacao = self.enterContext(patch.object(estoque, "transaction"))
        self.conexao = self.transacao.return_value.__enter__.return_value
        self.conexao.autocommit = False
        self.conexao.execute.return_value.fetchone.return_value = ("read committed",)
        self.repo = estoque.repositorio
        for nome in ("bloquear_produtos", "consultar_posicao", "inserir", "buscar_movimento", "listar_saldos"):
            self.enterContext(patch.object(self.repo, nome))
        self.repo.bloquear_produtos.return_value = {3: True}
        self.repo.consultar_posicao.return_value = (5, 2)
        self.repo.inserir.return_value = 21

    def test_perfis_e_acesso_a_consulta(self):
        estoque.listar_saldos(self.funcionario, " SKU ", criticos=True)
        self.repo.listar_saldos.assert_called_once_with("SKU", True, False, 26, 0)
        with self.assertRaisesRegex(estoque.EstoqueErro, "permissão"):
            estoque.registrar_ajuste(self.funcionario, 3, "A", "entrada", 1, "Motivo")
        with self.assertRaisesRegex(estoque.EstoqueErro, "permissão"):
            estoque.registrar_movimento_comercial(self.conexao, self.funcionario, "compra", 1, 3, "A", 1)
        self.transacao.assert_not_called()

    def test_locais_em_lote_deduplicam_e_preservam_saldos_zero_e_produtos_sem_movimentos(self):
        linhas = [
            {"produto_id": 3, "localizacao": "A", "saldo": 2},
            {"produto_id": 3, "localizacao": "B", "saldo": 0},
            {"produto_id": 5, "localizacao": "C", "saldo": 4},
        ]
        with patch.object(self.repo, "listar_locais_em_lote", return_value=linhas) as listar:
            self.assertEqual(estoque.listar_locais_em_lote(self.funcionario, []), {})
            with self.assertRaisesRegex(estoque.EstoqueErro, "permissão"):
                estoque.listar_locais_em_lote(None, [3])
            with self.assertRaises(estoque.EstoqueErro):
                estoque.listar_locais_em_lote(self.funcionario, [True])
            listar.assert_not_called()
            resultado = estoque.listar_locais_em_lote(self.funcionario, [5, 4, 3, 3])
            listar.assert_called_once_with([3, 4, 5])
        self.assertEqual(resultado, {
            3: [{"localizacao": "A", "saldo": 2}, {"localizacao": "B", "saldo": 0}],
            4: [], 5: [{"localizacao": "C", "saldo": 4}],
        })

    def test_rejeita_valores_invalidos_antes_da_transacao(self):
        for args in (("A", "entrada", 0, "M"), ("A", "saida", -1, "M"), ("A", "entrada", True, "M"),
                     ("A", "entrada", 2**31, "M"), ("A", "saida", 1, " "), (" ", "saida", 1, "M"),
                     ("A", "compra", 1, "M")):
            with self.subTest(args=args), self.assertRaises(estoque.EstoqueErro):
                estoque.registrar_ajuste(self.gestor, 3, *args)
        self.transacao.assert_not_called()

    def test_bloqueia_antes_de_consultar_e_grava_responsavel(self):
        chamadas = []
        self.repo.bloquear_produtos.side_effect = lambda *args: chamadas.append("bloqueio") or {3: True}
        self.repo.consultar_posicao.side_effect = lambda *args: chamadas.append("saldo") or (5, 2)
        self.assertEqual(estoque.registrar_ajuste(self.gestor, 3, " a-01 ", "saida", 5, "  Motivo "), 21)
        self.assertEqual(chamadas, ["bloqueio", "saldo"])
        self.repo.inserir.assert_called_once_with(self.conexao, 3, 7, "A-01", "ajuste_saida", 5, motivo="Motivo")
        self.transacao.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_saldo_negativo_ou_produto_inativo_abortam(self):
        with self.assertRaisesRegex(estoque.EstoqueErro, "saldo negativo"):
            estoque.registrar_ajuste(self.gestor, 3, "A", "saida", 6, "Motivo")
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], estoque.EstoqueErro)
        self.repo.bloquear_produtos.return_value = {3: False}
        with self.assertRaisesRegex(estoque.EstoqueErro, "inativo"):
            estoque.registrar_ajuste(self.gestor, 3, "A", "entrada", 1, "Motivo")
        self.repo.inserir.assert_not_called()

    def test_inventario_conserva_contagem_e_grava_so_a_diferenca(self):
        estoque.registrar_inventario(self.gestor, 3, "A", 0, "Contagem", 2)
        self.repo.inserir.assert_called_once_with(self.conexao, 3, 7, "A", "ajuste_saida", 5,
                                                  motivo="Contagem", quantidade_contada=0)
        self.repo.inserir.reset_mock()
        estoque.registrar_inventario(self.gestor, 3, "A", 8, "Contagem", 2)
        self.repo.inserir.assert_called_once_with(self.conexao, 3, 7, "A", "ajuste_entrada", 3,
                                                  motivo="Contagem", quantidade_contada=8)

    def test_inventario_sem_diferenca_ou_com_revisao_antiga_nao_grava(self):
        self.assertIsNone(estoque.registrar_inventario(self.gestor, 3, "A", 5, "Contagem", 2))
        with self.assertRaisesRegex(estoque.EstoqueErro, "após a consulta"):
            estoque.registrar_inventario(self.gestor, 3, "A", 5, "Contagem", 1)
        self.repo.inserir.assert_not_called()

    def test_estorno_cria_movimento_inverso_permitindo_produto_inativo(self):
        original = {"produto_id": 3, "localizacao": "A", "tipo": "ajuste_entrada", "quantidade": 2,
                    "estorno_de_id": None, "estornada": False}
        self.repo.buscar_movimento.return_value = original
        self.repo.bloquear_produtos.return_value = {3: False}
        estoque.estornar_ajuste(self.gestor, 11, "Correção")
        self.repo.inserir.assert_called_once_with(self.conexao, 3, 7, "A", "ajuste_saida", 2,
                                                  motivo="Correção", estorno_de_id=11)

    def test_estorno_manual_recusa_venda_e_revalida_estorno_apos_bloqueio(self):
        original = {"produto_id": 3, "localizacao": "A", "tipo": "saida", "quantidade": 2,
                    "estorno_de_id": None, "estornada": False}
        self.repo.buscar_movimento.return_value = original
        with self.assertRaisesRegex(estoque.EstoqueErro, "tipo permitido"):
            estoque.estornar_ajuste(self.gestor, 11, "Correção")
        original["tipo"] = "ajuste_saida"
        self.repo.buscar_movimento.side_effect = [original, original | {"estornada": True}]
        with self.assertRaisesRegex(estoque.EstoqueErro, "já foi estornada"):
            estoque.estornar_ajuste(self.gestor, 11, "Correção")
        self.repo.inserir.assert_not_called()

    def test_integracao_usa_conexao_do_chamador_e_vinculo_correto(self):
        for origem, tipo, campo in (("compra", "entrada", "item_compra_id"), ("venda", "saida", "item_venda_id"),
                                   ("ordem_servico", "saida", "item_ordem_servico_id")):
            with self.subTest(origem=origem):
                estoque.registrar_movimento_comercial(self.conexao, self.gestor, origem, 9, 3, "A", 1)
                self.repo.inserir.assert_called_with(self.conexao, 3, 7, "A", tipo, 1, **{campo: 9})
        self.transacao.assert_not_called()

    def test_integracao_rejeita_origem_invalida_antes_de_bloquear(self):
        for origem in (None, "ajuste", []):
            with self.subTest(origem=origem), self.assertRaisesRegex(estoque.EstoqueErro, "Origem comercial inválida"):
                estoque.registrar_movimento_comercial(self.conexao, self.gestor, origem, 9, 3, "A", 1)
        self.conexao.execute.assert_not_called()
        self.repo.inserir.assert_not_called()

    def test_estorno_comercial_usa_a_transacao_da_origem(self):
        self.repo.buscar_movimento.return_value = {
            "produto_id": 3, "localizacao": "A", "tipo": "saida", "quantidade": 2,
            "estorno_de_id": None, "estornada": False,
        }
        estoque.estornar_movimento_comercial(self.conexao, self.gestor, 11, "Cancelamento")
        self.repo.inserir.assert_called_once_with(self.conexao, 3, 7, "A", "entrada", 2,
                                                  motivo="Cancelamento", estorno_de_id=11)
        self.transacao.assert_not_called()

    def test_autocommit_sem_transacao_rejeita_movimentacao(self):
        self.conexao.autocommit = True
        self.conexao.info.transaction_status = estoque.TransactionStatus.IDLE
        with self.assertRaisesRegex(estoque.EstoqueErro, "Abra uma transação"):
            estoque.registrar_movimento_comercial(self.conexao, self.gestor, "venda", 9, 3, "A", 1)
        self.repo.bloquear_produtos.assert_not_called()
        self.repo.inserir.assert_not_called()

    def test_bloqueio_lote_ordena_ids_e_rejeita_isolamento_incompativel(self):
        self.repo.bloquear_produtos.return_value = {2: True, 3: True}
        estoque.bloquear_produtos(self.conexao, [3, 2, 3])
        self.repo.bloquear_produtos.assert_called_once_with(self.conexao, [2, 3])
        self.conexao.execute.return_value.fetchone.return_value = ("repeatable read",)
        with self.assertRaisesRegex(estoque.EstoqueErro, "READ COMMITTED"):
            estoque.bloquear_produtos(self.conexao, [3])

    def test_erro_de_banco_sai_da_transacao_antes_de_ser_tratado(self):
        self.repo.inserir.side_effect = errors.CheckViolation("detalhe oculto")
        with self.assertRaisesRegex(estoque.EstoqueErro, "vínculos da movimentação") as erro:
            estoque.registrar_ajuste(self.gestor, 3, "A", "entrada", 1, "Motivo")
        self.assertNotIn("detalhe oculto", str(erro.exception))
        self.assertIs(self.transacao.return_value.__exit__.call_args.args[0], errors.CheckViolation)

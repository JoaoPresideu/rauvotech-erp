import unittest
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from psycopg import OperationalError, errors

from database.cadastros import CategoriaIndisponivel
from services import cadastros
from services.autorizacao import UsuarioAutorizado


class TestCadastros(unittest.TestCase):
    def setUp(self):
        self.admin = UsuarioAutorizado(1, "Administrador", "administrador")
        self.gestor = UsuarioAutorizado(2, "Gestor", "gestor")
        self.funcionario = UsuarioAutorizado(3, "Funcionário", "funcionario")
        self.versao = datetime(2026, 1, 1, tzinfo=UTC)
        self.repo = cadastros.repositorio
        self.chamadas = {}
        for metodo in ("listar", "listar_categorias", "inserir", "atualizar", "excluir"):
            self.chamadas[metodo] = self.enterContext(patch.object(self.repo, metodo))

    def test_consulta_permitida_e_busca_normalizada(self):
        cadastros.listar(self.funcionario, "clientes", "  Ana  ", True, limite=26, deslocamento=25)
        self.repo.listar.assert_called_once_with("clientes", "Ana", True, 26, 25)
        cadastros.listar_categorias(self.funcionario)
        self.repo.listar_categorias.assert_called_once_with()

    def test_servico_recusa_operacoes_sem_permissao(self):
        casos = (
            (cadastros.listar, None, ("", None)),
            (cadastros.criar, self.funcionario, ({"nome": "A"},)),
            (cadastros.editar, self.funcionario, (15, self.versao, {"nome": "A"})),
            (cadastros.alterar_situacao, self.funcionario, (15, self.versao, False)),
            (cadastros.excluir, self.gestor, (15, self.versao)),
        )
        for operacao, usuario, argumentos in casos:
            with self.subTest(operacao=operacao.__name__), self.assertRaisesRegex(cadastros.CadastroErro, "permissão"):
                operacao(usuario, "categorias", *argumentos)
        with self.assertRaisesRegex(cadastros.CadastroErro, "Tipo de cadastro"):
            cadastros.listar(self.admin, "usuarios", "", None)
        for chamada in self.chamadas.values():
            chamada.assert_not_called()

    def test_clientes_e_fornecedores_normalizam_dados_opcionais(self):
        for entidade, documento, esperado in (
            ("clientes", "012.345.678-90", "01234567890"),
            ("fornecedores", "ab.123.cd4/5678-90", "AB123CD4567890"),
            ("clientes", " ", None),
        ):
            with self.subTest(entidade=entidade, documento=documento):
                cadastros.criar(self.gestor, entidade, {"nome": "  Cadastro  ", "documento": documento, "email": " "})
                self.repo.inserir.assert_called_with(entidade, {
                    "nome": "Cadastro", "documento": esperado, "email": None, "telefone": None,
                })

    def test_rejeita_campos_invalidos_antes_de_gravar(self):
        casos = (
            ("categorias", {"nome": " "}),
            ("clientes", {"nome": "A", "documento": "abc"}),
            ("clientes", {"nome": "A", "email": "sem-dominio@"}),
            ("fornecedores", {"nome": "A", "telefone": "123-x"}),
            ("servicos", {"nome": "A", "preco": "0,001"}),
            ("servicos", {"nome": "A", "preco": "1000000000000,00"}),
            ("servicos", {"nome": "A", "preco": "NaN"}),
            ("produtos", {"nome": "A", "sku": "", "categoria_id": 1, "preco_venda": "0"}),
            ("produtos", {"nome": "A", "sku": "A", "categoria_id": 0, "preco_venda": "0"}),
            ("produtos", {"nome": "A", "sku": "A", "categoria_id": 1, "preco_venda": "0", "estoque_minimo": -1}),
        )
        for entidade, dados in casos:
            with self.subTest(entidade=entidade, dados=dados), self.assertRaises(cadastros.CadastroErro):
                cadastros.criar(self.gestor, entidade, dados)
        self.repo.inserir.assert_not_called()

    def test_produto_normaliza_sku_e_preserva_precisao_sem_saldo(self):
        dados = {"nome": "Produto", "sku": " ab-1 ", "categoria_id": 7,
                 "preco_venda": "999999999999,99", "estoque_minimo": 3, "saldo": 999, "ativo": False}
        cadastros.criar(self.gestor, "produtos", dados)
        self.repo.inserir.assert_called_once_with("produtos", {
            "nome": "Produto", "sku": "AB-1", "categoria_id": 7,
            "preco_venda": Decimal("999999999999.99"), "estoque_minimo": 3,
        })

    def test_edicao_e_situacao_usam_versao(self):
        cadastros.editar(self.gestor, "servicos", 15, self.versao, {"nome": " A ", "preco": "0", "ativo": False})
        self.repo.atualizar.assert_called_once_with("servicos", 15, self.versao,
                                                   {"nome": "A", "descricao": None, "preco": Decimal(0)})
        for ativo in (False, True):
            cadastros.alterar_situacao(self.gestor, "servicos", 15, self.versao, ativo)
            self.repo.atualizar.assert_called_with("servicos", 15, self.versao, {"ativo": ativo})

    def test_edicao_e_exclusao_informam_conflito(self):
        self.repo.atualizar.return_value = False
        self.repo.excluir.return_value = False
        with self.assertRaisesRegex(cadastros.CadastroErro, "registro mudou"):
            cadastros.editar(self.gestor, "categorias", 15, self.versao, {"nome": "A"})
        with self.assertRaisesRegex(cadastros.CadastroErro, "registro mudou"):
            cadastros.excluir(self.admin, "categorias", 15, self.versao, confirmado=True)

    def test_exclusao_exige_confirmacao_e_trata_vinculos(self):
        with self.assertRaisesRegex(cadastros.CadastroErro, "Confirme"):
            cadastros.excluir(self.admin, "clientes", 15, self.versao)
        self.repo.excluir.assert_not_called()
        self.repo.excluir.side_effect = errors.ForeignKeyViolation("detalhe interno")
        with self.assertRaisesRegex(cadastros.CadastroErro, "vínculos.*inativação"):
            cadastros.excluir(self.admin, "clientes", 15, self.versao, confirmado=True)
        self.repo.excluir.assert_called_once_with("clientes", 15, self.versao)

    def test_traduz_duplicidade_categoria_indisponivel_e_falhas(self):
        dados = {"nome": "Produto", "sku": "A", "categoria_id": 1, "preco_venda": "0"}
        for tipo_erro, mensagem in (
            (errors.UniqueViolation, "SKU"),
            (CategoriaIndisponivel, "categoria ativa"),
            (errors.ForeignKeyViolation, "categoria selecionada"),
            (errors.CheckViolation, "restrições"),
            (OperationalError, "Consulte os cadastros antes de repetir"),
        ):
            with self.subTest(tipo=tipo_erro):
                self.repo.inserir.side_effect = tipo_erro("detalhe interno")
                with self.assertRaisesRegex(cadastros.CadastroErro, mensagem) as contexto:
                    cadastros.criar(self.gestor, "produtos", dados)
                self.assertNotIn("detalhe interno", str(contexto.exception))

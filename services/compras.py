"""Regras de pedidos, recebimentos e cancelamentos de Compras."""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext

from psycopg import Error, errors

from database import compras as repositorio
from database.connection import DatabaseConnectionError, transaction
from services import cadastros, estoque


SITUACOES = {
    "pedido": "Pedido",
    "recebida_parcialmente": "Recebida parcialmente",
    "recebida": "Recebida",
    "cancelada": "Cancelada",
}
MAX_VALOR = Decimal("999999999999.99")
CENTAVO = Decimal("0.01")
FUSO = timezone(timedelta(hours=-3))


class CompraErro(RuntimeError):
    """Erro de Compras que pode ser mostrado ao operador."""


@dataclass(frozen=True)
class ItemPedido:
    produto_id: int
    quantidade: int
    custo_unitario: Decimal
    desconto: Decimal

    @property
    def total(self):
        return self.quantidade * self.custo_unitario - self.desconto


def pode(usuario, *, gravar=False):
    return cadastros.pode(usuario, "criar" if gravar else "consultar")


def _exigir(usuario, *, gravar=False):
    if not pode(usuario, gravar=gravar):
        raise CompraErro("Seu perfil não tem permissão para esta operação de compras.")


def _inteiro(valor, campo, *, minimo=1, maximo=2**63 - 1):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise CompraErro(f"Informe {campo} como inteiro entre {minimo} e {maximo}.")
    return valor


def _texto(valor, campo, *, obrigatorio=False):
    if not isinstance(valor, str) or "\x00" in valor or (obrigatorio and not valor.strip()):
        raise CompraErro(f"Informe {campo} válido.")
    return valor.strip()


def _moeda(valor, campo):
    if not isinstance(valor, (str, Decimal, int)) or not re.fullmatch(
        r"[0-9]{1,12}(?:[,.][0-9]{1,2})?", str(valor).strip()
    ):
        # Decimais como 0E-8 ou 1.000 podem representar valores exatos em centavos.
        if isinstance(valor, Decimal) and valor.is_finite() and 0 <= valor <= MAX_VALOR:
            normalizado = valor.quantize(CENTAVO)
            if normalizado == valor:
                return normalizado
        raise CompraErro(f"Informe {campo} entre 0 e 999999999999,99, com até duas casas decimais.")
    return Decimal(str(valor).strip().replace(",", "."))


def validar_item(produto_id, quantidade, custo_unitario, desconto):
    item = ItemPedido(
        _inteiro(produto_id, "o produto"),
        _inteiro(quantidade, "a quantidade", maximo=estoque.MAX_QUANTIDADE),
        _moeda(custo_unitario, "o custo unitário"),
        _moeda(desconto, "o desconto"),
    )
    if item.total < 0:
        raise CompraErro("O desconto não pode exceder o valor bruto do item.")
    return item


def _data(valor, campo):
    if type(valor) is not date:
        raise CompraErro(f"Informe {campo} válido.")
    return datetime.combine(valor, time.min, FUSO)


@contextmanager
def _tratar_banco():
    try:
        yield
    except estoque.EstoqueErro as erro:
        raise CompraErro(str(erro)) from None
    except (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable):
        raise CompraErro("Houve uma operação concorrente. Atualize a compra antes de tentar novamente.") from None
    except (DatabaseConnectionError, Error):
        raise CompraErro("Não foi possível concluir a operação. Consulte o histórico antes de repetir uma gravação.") from None


def listar(usuario, busca="", *, situacao=None, inicio=None, fim=None, limite=26, deslocamento=0):
    _exigir(usuario)
    busca = _texto(busca, "um termo para pesquisa")
    if situacao is not None and (not isinstance(situacao, str) or situacao not in SITUACOES):
        raise CompraErro("Selecione uma situação válida.")
    inicio = _data(inicio, "a data inicial") if inicio is not None else None
    fim = _data(fim, "a data final") if fim is not None else None
    if inicio and fim and inicio > fim:
        raise CompraErro("A data inicial deve ser anterior ou igual à data final.")
    if fim is not None:
        if fim.date() == date.max:
            raise CompraErro("Selecione uma data final anterior a 31/12/9999.")
        fim += timedelta(days=1)
    with _tratar_banco(), transaction() as conexao:
        return repositorio.listar(conexao, busca, situacao, inicio, fim,
                                  _inteiro(limite, "o limite", maximo=100),
                                  _inteiro(deslocamento, "o deslocamento", minimo=0))


def _posicao(itens, movimentos):
    por_id = {item["id"]: item for item in itens}
    originais = {}
    estornados = set()
    recebidas = dict.fromkeys(por_id, 0)
    for movimento in movimentos:
        origem = movimento["estorno_de_id"]
        if origem is None:
            item = por_id.get(movimento["item_compra_id"])
            if (item is None or movimento["tipo"] != "entrada"
                    or movimento["produto_id"] != item["produto_id"]
                    or movimento["item_venda_id"] is not None
                    or movimento["item_ordem_servico_id"] is not None):
                raise CompraErro("O histórico contém um movimento com origem incompatível.")
            originais[movimento["id"]] = movimento
            recebidas[item["id"]] += movimento["quantidade"]
        else:
            # A FK composta garante inversão, produto, local e quantidade do estorno.
            original = originais.get(origem)
            if original is None or origem in estornados:
                raise CompraErro("O histórico contém um estorno com origem incompatível.")
            estornados.add(origem)
            recebidas[original["item_compra_id"]] -= movimento["quantidade"]
    for item in itens:
        item["recebida"] = recebidas[item["id"]]
        item["pendente"] = item["quantidade"] - item["recebida"]
        if not 0 <= item["pendente"] <= item["quantidade"]:
            raise CompraErro("As quantidades registradas no histórico são inconsistentes.")
    return [movimento for id_, movimento in originais.items() if id_ not in estornados]


def consultar(usuario, compra_id):
    _exigir(usuario)
    compra_id = _inteiro(compra_id, "a compra")
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        compra = repositorio.cabecalho(conexao, compra_id)
        if compra is None:
            raise CompraErro("Compra não encontrada. Atualize a consulta.")
        itens = repositorio.itens(conexao, compra_id)
        movimentos = repositorio.movimentos(conexao, compra_id)
        _posicao(itens, movimentos)
        return dict(compra, itens=itens, movimentos=movimentos, revisao=len(movimentos),
                    titulos=repositorio.titulos(conexao, compra_id),
                    total=sum((item["total"] for item in itens), Decimal("0.00")))


def registrar(usuario, fornecedor_id, itens, referencia=""):
    _exigir(usuario, gravar=True)
    fornecedor_id = _inteiro(fornecedor_id, "o fornecedor")
    referencia = _texto(referencia, "uma referência") or None
    if not isinstance(itens, (list, tuple)) or not itens or any(not isinstance(i, ItemPedido) for i in itens):
        raise CompraErro("Adicione pelo menos um item válido ao pedido.")
    itens = [validar_item(i.produto_id, i.quantidade, i.custo_unitario, i.desconto) for i in itens]
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        if not repositorio.fornecedor_ativo(conexao, fornecedor_id):
            raise CompraErro("Selecione um fornecedor ativo.")
        produtos = estoque.bloquear_produtos(conexao, [item.produto_id for item in itens])
        if not all(produtos.values()):
            raise CompraErro("Selecione apenas produtos ativos.")
        return repositorio.inserir(conexao, fornecedor_id, usuario.id, referencia, itens)


def _bloquear_posicao(conexao, compra_id, revisao, situacoes):
    conexao.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    compra = repositorio.bloquear_compra(conexao, compra_id)
    if compra is None or compra[0] not in situacoes:
        raise CompraErro("A situação atual da compra não permite esta operação.")
    itens = repositorio.itens(conexao, compra_id)
    movimentos = repositorio.movimentos(conexao, compra_id)
    if revisao != len(movimentos):
        raise CompraErro("O histórico mudou após a consulta. Atualize a conferência.")
    if not itens:
        raise CompraErro("A compra não possui itens registrados.")
    abertos = _posicao(itens, movimentos)
    return itens, abertos


def _desconto_acumulado(item, quantidade):
    with localcontext() as contexto:
        contexto.prec = 40
        return (item["desconto"] * quantidade / item["quantidade"]).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def valor_recebimento(item, quantidade):
    antes = item["recebida"]
    desconto = _desconto_acumulado(item, antes + quantidade) - _desconto_acumulado(item, antes)
    return quantidade * item["custo_unitario"] - desconto


def receber(usuario, compra_id, revisao, quantidades, localizacao, vencimento=None):
    _exigir(usuario, gravar=True)
    compra_id = _inteiro(compra_id, "a compra")
    revisao = _inteiro(revisao, "a revisão", minimo=0)
    if not isinstance(quantidades, dict) or not quantidades:
        raise CompraErro("Informe a quantidade a receber de pelo menos um item.")
    for item_id, quantidade in quantidades.items():
        _inteiro(item_id, "o item")
        _inteiro(quantidade, "a quantidade", maximo=estoque.MAX_QUANTIDADE)
    with _tratar_banco(), transaction() as conexao:
        localizacao = estoque.normalizar_localizacao(localizacao)
        itens, _ = _bloquear_posicao(conexao, compra_id, revisao, ("pedido", "recebida_parcialmente"))
        por_id = {item["id"]: item for item in itens}
        if not quantidades.keys() <= por_id.keys():
            raise CompraErro("Selecione apenas itens desta compra.")
        operacao = [(por_id[id_], qtd) for id_, qtd in quantidades.items()]
        if any(qtd > item["pendente"] for item, qtd in operacao):
            raise CompraErro("A quantidade a receber excede a quantidade pendente.")
        valor = sum(valor_recebimento(item, qtd) for item, qtd in operacao)
        if valor > MAX_VALOR:
            raise CompraErro("O valor excede o limite de um título. Divida em recebimentos menores.")
        if valor:
            vencimento = _data(vencimento, "o vencimento")
        produtos = estoque.bloquear_produtos(conexao, [item["produto_id"] for item, _ in operacao])
        if not all(produtos.values()):
            raise CompraErro("O recebimento exige produtos ativos.")
        for item, qtd in operacao:
            estoque.registrar_movimento_comercial(
                conexao, usuario, "compra", item["id"], item["produto_id"], localizacao, qtd,
            )
        if valor:
            repositorio.inserir_titulo(conexao, compra_id, usuario.id, valor, vencimento)
        completa = all(item["pendente"] == quantidades.get(item["id"], 0) for item in itens)
        repositorio.atualizar_recebimento(conexao, compra_id, completa)
    return valor


def cancelar(usuario, compra_id, revisao, motivo, *, confirmado=False):
    _exigir(usuario, gravar=True)
    compra_id = _inteiro(compra_id, "a compra")
    revisao = _inteiro(revisao, "a revisão", minimo=0)
    motivo = _texto(motivo, "uma justificativa", obrigatorio=True)
    if confirmado is not True:
        raise CompraErro("Confirme o cancelamento integral da compra.")
    with _tratar_banco(), transaction() as conexao:
        _, abertos = _bloquear_posicao(conexao, compra_id, revisao,
                                       ("pedido", "recebida_parcialmente", "recebida"))
        if abertos:
            estoque.bloquear_produtos(conexao, [movimento["produto_id"] for movimento in abertos])
        repositorio.bloquear_titulos(conexao, compra_id)
        if any(titulo["liquidado"] > 0 for titulo in repositorio.titulos(conexao, compra_id)):
            raise CompraErro("Há pagamentos sem estorno. Regularize o financeiro antes de cancelar.")
        for movimento in abertos:
            estoque.estornar_movimento_comercial(conexao, usuario, movimento["id"], motivo)
        try:
            repositorio.cancelar(conexao, compra_id, usuario.id, motivo)
        except errors.UndefinedColumn:
            raise CompraErro("O banco precisa da migração de auditoria de cancelamentos de Compras.") from None

"""Orçamentos, faturamento e cancelamento de vendas."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext

from psycopg import Error, errors

from database import estoque as estoque_db
from database import vendas as repositorio
from database.connection import DatabaseConnectionError, transaction
from services import cadastros, estoque
from services.valores_comerciais import CENTAVO, MAX_VALOR, moeda


SITUACOES = {"orcamento": "Orçamento", "pedido": "Pedido", "faturada": "Faturada", "cancelada": "Cancelada"}
FUSO = timezone(timedelta(hours=-3))


class VendaErro(RuntimeError):
    """Erro de Vendas que pode ser exibido ao operador."""


@dataclass(frozen=True)
class ItemOrcamento:
    produto_id: int
    quantidade: int
    preco_unitario: Decimal
    custo_unitario: Decimal
    desconto: Decimal

    @property
    def total(self):
        return self.quantidade * self.preco_unitario - self.desconto


@dataclass(frozen=True)
class PosicaoSaida:
    produto_id: int
    localizacao: str
    quantidade: int
    saldo: int
    revisao: int


@dataclass(frozen=True)
class Conferencia:
    venda_id: int
    pedido_em: datetime
    locais: tuple[tuple[int, str], ...]
    posicoes: tuple[PosicaoSaida, ...]


def pode(usuario, *, gravar=False):
    return cadastros.pode(usuario, "criar" if gravar else "consultar")


def _exigir(usuario, *, gravar=False):
    if not pode(usuario, gravar=gravar):
        raise VendaErro("Seu perfil não tem permissão para esta operação de vendas.")


def _inteiro(valor, campo, *, minimo=1, maximo=2**63 - 1):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise VendaErro(f"Informe {campo} como inteiro entre {minimo} e {maximo}.")
    return valor


def _texto(valor, campo, *, obrigatorio=False):
    if not isinstance(valor, str) or "\x00" in valor or (obrigatorio and not valor.strip()):
        raise VendaErro(f"Informe {campo} válido.")
    return valor.strip()


def _moeda(valor, campo):
    try:
        return moeda(valor, campo)
    except ValueError as erro:
        raise VendaErro(str(erro)) from None


def validar_item(produto_id, quantidade, preco, custo, desconto):
    item = ItemOrcamento(
        _inteiro(produto_id, "o produto"),
        _inteiro(quantidade, "a quantidade", maximo=estoque.MAX_QUANTIDADE),
        _moeda(preco, "o preço unitário"), _moeda(custo, "o custo unitário"), _moeda(desconto, "o desconto"),
    )
    if item.total < 0:
        raise VendaErro("O desconto não pode exceder o valor bruto do item.")
    return item


def _data(valor, campo):
    if type(valor) is not date:
        raise VendaErro(f"Informe {campo} válido.")
    return datetime.combine(valor, time.min, FUSO)


@contextmanager
def _tratar_banco():
    try:
        yield
    except estoque.EstoqueErro as erro:
        raise VendaErro(str(erro)) from None
    except (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable):
        raise VendaErro("Houve uma operação concorrente. Atualize a venda e a conferência.") from None
    except (DatabaseConnectionError, Error):
        raise VendaErro("Não foi possível confirmar o resultado da operação. Consulte as vendas e o histórico antes de repetir.") from None


def listar(usuario, busca="", *, situacao=None, inicio=None, fim=None, limite=26, deslocamento=0):
    _exigir(usuario)
    busca = _texto(busca, "um termo para pesquisa")
    if situacao is not None and (not isinstance(situacao, str) or situacao not in SITUACOES):
        raise VendaErro("Selecione uma situação válida.")
    inicio = _data(inicio, "a data inicial") if inicio is not None else None
    fim = _data(fim, "a data final") if fim is not None else None
    if inicio and fim and inicio > fim:
        raise VendaErro("A data inicial deve ser anterior ou igual à data final.")
    if fim and fim.date() == date.max:
        raise VendaErro("Selecione uma data final anterior a 31/12/9999.")
    limite = _inteiro(limite, "o limite", maximo=100)
    deslocamento = _inteiro(deslocamento, "o deslocamento", minimo=0)
    with _tratar_banco(), transaction() as conexao:
        return repositorio.listar(conexao, busca, situacao, inicio, fim + timedelta(days=1) if fim else None,
                                  limite, deslocamento)


def _total(itens):
    return sum((item["total"] for item in itens), Decimal("0.00"))


def consultar(usuario, venda_id):
    _exigir(usuario)
    venda_id = _inteiro(venda_id, "a venda")
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        venda = repositorio.cabecalho(conexao, venda_id)
        if venda is None:
            raise VendaErro("Venda não encontrada. Atualize a consulta.")
        itens = repositorio.itens(conexao, venda_id)
        movimentos = repositorio.movimentos(conexao, venda_id)
        operadores = {m["usuario_id"]: m["responsavel"] for m in movimentos if m["estorno_de_id"] is None}
        return dict(venda, itens=itens, movimentos=movimentos, total=_total(itens),
                    titulos=repositorio.titulos(conexao, venda_id),
                    responsavel_faturamento=next(iter(operadores.values())) if len(operadores) == 1 else None)


def sugerir_custo(usuario, produto_id):
    _exigir(usuario, gravar=True)
    produto_id = _inteiro(produto_id, "o produto")
    with _tratar_banco(), transaction() as conexao:
        aquisicao = repositorio.ultima_aquisicao(conexao, produto_id)
    if aquisicao is None:
        return None
    liquido, quantidade = aquisicao
    with localcontext() as contexto:
        contexto.prec = 40
        return (liquido / quantidade).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def registrar(usuario, cliente_id, itens):
    _exigir(usuario, gravar=True)
    if cliente_id is not None:
        _inteiro(cliente_id, "o cliente")
    if not isinstance(itens, (list, tuple)) or not itens or any(not isinstance(i, ItemOrcamento) for i in itens):
        raise VendaErro("Adicione pelo menos um item válido ao orçamento.")
    itens = [validar_item(i.produto_id, i.quantidade, i.preco_unitario, i.custo_unitario, i.desconto) for i in itens]
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        if cliente_id is not None and not repositorio.cliente_ativo(conexao, cliente_id):
            raise VendaErro("Selecione um cliente ativo ou escolha venda sem cliente identificado.")
        produtos = estoque.bloquear_produtos(conexao, [item.produto_id for item in itens])
        if not all(produtos.values()):
            raise VendaErro("Selecione apenas produtos ativos.")
        return repositorio.inserir(conexao, cliente_id, usuario.id, itens)


def _bloquear(conexao, venda_id, situacoes):
    conexao.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    venda = repositorio.bloquear_venda(conexao, venda_id)
    if venda is None or venda[0] not in situacoes:
        raise VendaErro("A situação atual da venda não permite esta operação.")
    return venda


def confirmar_pedido(usuario, venda_id):
    _exigir(usuario, gravar=True)
    venda_id = _inteiro(venda_id, "a venda")
    with _tratar_banco(), transaction() as conexao:
        _bloquear(conexao, venda_id, ("orcamento",))
        if not repositorio.itens(conexao, venda_id):
            raise VendaErro("O orçamento não possui itens registrados.")
        repositorio.confirmar_pedido(conexao, venda_id)


def _locais_normalizados(locais):
    if not isinstance(locais, dict) or not locais:
        raise VendaErro("Informe a localização de saída de cada item.")
    return {_inteiro(item_id, "o item"): estoque.normalizar_localizacao(local) for item_id, local in locais.items()}


def _posicoes(conexao, itens, locais):
    if not itens or locais.keys() != {item["id"] for item in itens}:
        raise VendaErro("Informe a localização de saída de todos os itens do pedido.")
    quantidades = Counter()
    for item in itens:
        quantidades[item["produto_id"], locais[item["id"]]] += item["quantidade"]
    return tuple(
        PosicaoSaida(produto, local, quantidade, *estoque_db.consultar_posicao(conexao, produto, local))
        for (produto, local), quantidade in sorted(quantidades.items())
    )


def conferir_faturamento(usuario, venda_id, locais):
    _exigir(usuario, gravar=True)
    venda_id = _inteiro(venda_id, "a venda")
    with _tratar_banco(), transaction() as conexao:
        locais = _locais_normalizados(locais)
        conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        venda = repositorio.cabecalho(conexao, venda_id)
        if venda is None or venda["situacao"] != "pedido":
            raise VendaErro("Somente pedidos podem ser conferidos para faturamento.")
        itens = repositorio.itens(conexao, venda_id)
        return Conferencia(venda_id, venda["pedido_em"], tuple(sorted(locais.items())), _posicoes(conexao, itens, locais))


def faturar(usuario, venda_id, conferencia, referencia="", vencimento=None):
    _exigir(usuario, gravar=True)
    venda_id = _inteiro(venda_id, "a venda")
    if not isinstance(conferencia, Conferencia) or conferencia.venda_id != venda_id:
        raise VendaErro("Confira a disponibilidade deste pedido antes de faturar.")
    referencia = _texto(referencia, "a referência de faturamento") or None
    with _tratar_banco(), transaction() as conexao:
        locais = _locais_normalizados(dict(conferencia.locais))
        _, pedido_em = _bloquear(conexao, venda_id, ("pedido",))
        if pedido_em != conferencia.pedido_em:
            raise VendaErro("O pedido mudou. Atualize a conferência.")
        itens = repositorio.itens(conexao, venda_id)
        if not itens or locais.keys() != {item["id"] for item in itens}:
            raise VendaErro("Os itens do pedido mudaram. Atualize a conferência.")
        if repositorio.movimentos(conexao, venda_id) or repositorio.titulos(conexao, venda_id):
            raise VendaErro("O pedido já possui efeitos operacionais. Verifique seu histórico.")
        valor = _total(itens)
        if valor > MAX_VALOR:
            raise VendaErro("O total excede o limite de um título financeiro.")
        if valor:
            vencimento = _data(vencimento, "o vencimento")
        produtos = estoque.bloquear_produtos(conexao, [item["produto_id"] for item in itens])
        if not all(produtos.values()):
            raise VendaErro("O faturamento exige produtos ativos.")
        posicoes = _posicoes(conexao, itens, locais)
        for posicao in posicoes:
            if posicao.saldo < posicao.quantidade:
                raise VendaErro(f"Saldo insuficiente para o produto #{posicao.produto_id} em {posicao.localizacao}.")
        if posicoes != conferencia.posicoes:
            raise VendaErro("O estoque mudou após a consulta. Atualize a conferência.")
        for item in itens:
            estoque.registrar_movimento_comercial(
                conexao, usuario, "venda", item["id"], item["produto_id"], locais[item["id"]], item["quantidade"],
            )
        if valor:
            repositorio.inserir_titulo(conexao, venda_id, usuario.id, valor, vencimento)
        repositorio.faturar(conexao, venda_id, referencia)
    return valor


def _saidas_a_estornar(itens, movimentos):
    por_item = {item["id"]: item for item in itens}
    originais = {}
    vinculados = set()
    for movimento in movimentos:
        if movimento["estorno_de_id"] is not None:
            continue
        item = por_item.get(movimento["item_venda_id"])
        if (item is None or item["id"] in vinculados or movimento["tipo"] != "saida"
                or movimento["produto_id"] != item["produto_id"] or movimento["quantidade"] != item["quantidade"]
                or movimento["item_compra_id"] is not None or movimento["item_ordem_servico_id"] is not None):
            raise VendaErro("O histórico contém uma saída de origem ou quantidade incompatível.")
        originais[movimento["id"]] = movimento
        vinculados.add(item["id"])
    # A FK composta garante produto, localização e quantidade iguais e tipo inverso.
    if not itens or vinculados != por_item.keys():
        raise VendaErro("O histórico de saídas da venda está incompleto ou inconsistente.")
    estornados = set()
    for movimento in movimentos:
        origem = movimento["estorno_de_id"]
        if origem is None:
            continue
        original = originais.get(origem)
        if (original is None or origem in estornados or movimento["tipo"] != "entrada"
                or any(movimento[campo] != original[campo] for campo in ("produto_id", "localizacao", "quantidade"))
                or any(movimento[campo] is not None for campo in ("item_venda_id", "item_compra_id", "item_ordem_servico_id"))):
            raise VendaErro("O histórico contém um estorno com origem incompatível.")
        estornados.add(origem)
    return [movimento for id_, movimento in originais.items() if id_ not in estornados]


def cancelar(usuario, venda_id, situacao_conferida, motivo, *, confirmado=False):
    _exigir(usuario, gravar=True)
    venda_id = _inteiro(venda_id, "a venda")
    motivo = _texto(motivo, "uma justificativa", obrigatorio=True)
    if confirmado is not True:
        raise VendaErro("Confirme o cancelamento integral da venda.")
    with _tratar_banco(), transaction() as conexao:
        situacao, _ = _bloquear(conexao, venda_id, ("orcamento", "pedido", "faturada"))
        if situacao != situacao_conferida:
            raise VendaErro("A venda mudou. Atualize a consulta antes de cancelar.")
        movimentos = repositorio.movimentos(conexao, venda_id)
        if situacao == "faturada":
            abertos = _saidas_a_estornar(repositorio.itens(conexao, venda_id), movimentos)
            if abertos:
                estoque.bloquear_produtos(conexao, [m["produto_id"] for m in abertos])
            repositorio.bloquear_titulos(conexao, venda_id)
            titulos = repositorio.titulos(conexao, venda_id)
            if any(titulo.get("inconsistente") for titulo in titulos):
                raise VendaErro("Há histórico financeiro inconsistente. Revise os títulos antes de cancelar.")
            if any(titulo["liquidado"] > 0 for titulo in titulos):
                raise VendaErro("Há recebimentos financeiros sem estorno. Regularize o financeiro antes de cancelar.")
            for movimento in abertos:
                estoque.estornar_movimento_comercial(conexao, usuario, movimento["id"], motivo)
            repositorio.cancelar_titulos(conexao, venda_id, usuario.id, motivo)
        elif movimentos or repositorio.titulos(conexao, venda_id):
            raise VendaErro("Uma venda sem faturamento possui efeitos operacionais. Verifique seu histórico.")
        try:
            repositorio.cancelar(conexao, venda_id, usuario.id, motivo)
        except errors.UndefinedColumn:
            raise VendaErro("O banco precisa da migração de auditoria de cancelamentos de Vendas.") from None

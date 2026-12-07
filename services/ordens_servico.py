"""Fluxo, autorização e integrações transacionais de ordens de serviço."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from psycopg import Error, errors

from database import estoque as estoque_db
from database import ordens_servico as repositorio
from database.connection import DatabaseConnectionError, transaction
from database.vendas import cliente_ativo
from services import cadastros, estoque, vendas
from services.valores_comerciais import MAX_VALOR, moeda

SITUACOES = {
    "aberta": "Aberta", "em_diagnostico": "Em diagnóstico",
    "aguardando_aprovacao": "Aguardando aprovação", "em_execucao": "Em execução",
    "concluida": "Concluída", "entregue": "Entregue", "cancelada": "Cancelada",
}
CANCELAVEIS = ("aberta", "em_diagnostico", "aguardando_aprovacao", "em_execucao", "concluida")


class OrdemServicoErro(RuntimeError):
    """Erro de OS que pode ser exibido ao operador."""


@dataclass(frozen=True)
class ItemOrcamento:
    produto_id: int | None
    servico_id: int | None
    quantidade: int
    preco_unitario: Decimal
    custo_unitario: Decimal
    desconto: Decimal

    @property
    def total(self):
        return self.quantidade * self.preco_unitario - self.desconto


@dataclass(frozen=True)
class Conferencia:
    ordem_id: int
    revisao: int
    locais: tuple[tuple[int, str], ...]
    posicoes: tuple[vendas.PosicaoSaida, ...]


def pode(usuario, *, gravar=False):
    return cadastros.pode(usuario, "criar" if gravar else "consultar")


def _exigir(usuario, *, gravar=False):
    if not pode(usuario, gravar=gravar):
        raise OrdemServicoErro("Seu perfil não tem permissão para esta operação de ordem de serviço.")


def _inteiro(valor, campo, *, minimo=1, maximo=2**63 - 1):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise OrdemServicoErro(f"Informe {campo} como inteiro entre {minimo} e {maximo}.")
    return valor


def _texto(valor, campo, *, obrigatorio=False):
    if not isinstance(valor, str) or "\x00" in valor or (obrigatorio and not valor.strip()):
        raise OrdemServicoErro(f"Informe {campo} válido.")
    return valor.strip()


def _data(valor, campo):
    if type(valor) is not date:
        raise OrdemServicoErro(f"Informe {campo} válido.")
    return datetime.combine(valor, time.min, vendas.FUSO)


@contextmanager
def _tratar_banco():
    try:
        yield
    except estoque.EstoqueErro as erro:
        raise OrdemServicoErro(str(erro)) from None
    except (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable):
        raise OrdemServicoErro("Houve uma operação concorrente. Atualize a consulta e a conferência.") from None
    except (DatabaseConnectionError, Error):
        raise OrdemServicoErro("Não foi possível confirmar o resultado da operação. Consulte as OS e o histórico antes de repetir.") from None


def validar_item(produto_id, servico_id, quantidade, preco, custo, desconto):
    if (produto_id is None) == (servico_id is None):
        raise OrdemServicoErro("Cada item deve indicar exatamente um produto ou serviço.")
    _inteiro(produto_id if produto_id is not None else servico_id, "o cadastro do item")
    _inteiro(quantidade, "a quantidade", maximo=estoque.MAX_QUANTIDADE)
    try:
        item = ItemOrcamento(produto_id, servico_id, quantidade, moeda(preco, "o preço unitário"),
                             moeda(custo, "o custo unitário"), moeda(desconto, "o desconto"))
    except ValueError as erro:
        raise OrdemServicoErro(str(erro)) from None
    if item.total < 0:
        raise OrdemServicoErro("O desconto não pode exceder o valor bruto do item.")
    return item


def sugerir_custo(usuario, produto_id):
    _exigir(usuario, gravar=True)
    try:
        return vendas.sugerir_custo(usuario, produto_id)
    except vendas.VendaErro as erro:
        raise OrdemServicoErro(str(erro)) from None


def listar_tecnicos(usuario, busca=""):
    _exigir(usuario, gravar=True)
    with _tratar_banco(), transaction() as conexao:
        return repositorio.listar_tecnicos(conexao, _texto(busca, "a busca"))


def listar(usuario, busca="", *, situacao=None, inicio=None, fim=None, limite=26, deslocamento=0):
    _exigir(usuario)
    busca = _texto(busca, "a busca")
    if situacao is not None and (not isinstance(situacao, str) or situacao not in SITUACOES):
        raise OrdemServicoErro("Selecione uma situação válida.")
    inicio = _data(inicio, "a data inicial") if inicio is not None else None
    fim = _data(fim, "a data final") if fim is not None else None
    if fim and (fim.date() == date.max or inicio and inicio > fim):
        raise OrdemServicoErro("Selecione um período válido.")
    limite = _inteiro(limite, "o limite", maximo=100)
    deslocamento = _inteiro(deslocamento, "o deslocamento", minimo=0)
    with _tratar_banco(), transaction() as conexao:
        return repositorio.listar(conexao, busca, situacao, inicio, fim + timedelta(days=1) if fim else None,
                                  limite, deslocamento)


def _total(itens):
    return sum((item["total"] for item in itens), Decimal("0.00"))


def consultar(usuario, ordem_id):
    _exigir(usuario)
    _inteiro(ordem_id, "a OS")
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        ordem = repositorio.cabecalho(conexao, ordem_id)
        if ordem is None:
            raise OrdemServicoErro("Ordem de serviço não encontrada.")
        itens = repositorio.itens(conexao, ordem_id)
        return dict(ordem, itens=itens, total=_total(itens), historico=repositorio.historico(conexao, ordem_id),
                    movimentos=repositorio.movimentos(conexao, ordem_id), titulos=repositorio.titulos(conexao, ordem_id))


def _validar_tecnico(conexao, tecnico_id):
    if tecnico_id is not None and not repositorio.tecnico_ativo(conexao, _inteiro(tecnico_id, "o técnico")):
        raise OrdemServicoErro("Selecione um técnico ativo.")


def abrir(usuario, cliente_id, equipamento, problema, *, numero_serie="", tecnico_id=None):
    _exigir(usuario, gravar=True)
    _inteiro(cliente_id, "o cliente")
    equipamento = _texto(equipamento, "o equipamento", obrigatorio=True)
    problema = _texto(problema, "o problema relatado", obrigatorio=True)
    numero_serie = _texto(numero_serie, "o número de série") or None
    with _tratar_banco(), transaction() as conexao:
        if not cliente_ativo(conexao, cliente_id):
            raise OrdemServicoErro("Selecione um cliente ativo.")
        _validar_tecnico(conexao, tecnico_id)
        ordem_id, aberta_em = repositorio.inserir(
            conexao, cliente_id, usuario.id, tecnico_id, equipamento, numero_serie, problema,
        )
        repositorio.registrar_evento(conexao, ordem_id, usuario.id, None, "aberta", aberta_em)
        return ordem_id


@contextmanager
def _operacao(usuario, ordem_id, situacoes):
    _exigir(usuario, gravar=True)
    _inteiro(ordem_id, "a OS")
    with _tratar_banco(), transaction() as conexao:
        conexao.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        ordem = repositorio.bloquear(conexao, ordem_id)
        if ordem is None or ordem["situacao"] not in situacoes:
            raise OrdemServicoErro("A situação atual da OS não permite esta operação.")
        yield conexao, ordem


def _transicionar(conexao, ordem, usuario, nova, observacao=None):
    repositorio.transicionar(conexao, ordem["id"], usuario.id, ordem["situacao"], nova, observacao)


def iniciar_diagnostico(usuario, ordem_id):
    with _operacao(usuario, ordem_id, ("aberta",)) as (conexao, ordem):
        _transicionar(conexao, ordem, usuario, "em_diagnostico")


def _exigir_revisao(ordem, revisao):
    if _inteiro(revisao, "a revisão", minimo=0) != ordem["revisao"]:
        raise OrdemServicoErro("A OS mudou. Atualize o formulário antes de gravar.")


def salvar_diagnostico(usuario, ordem_id, revisao, tecnico_id, diagnostico):
    with _operacao(usuario, ordem_id, ("em_diagnostico",)) as (conexao, ordem):
        _exigir_revisao(ordem, revisao)
        _validar_tecnico(conexao, tecnico_id)
        diagnostico = _texto(diagnostico, "o diagnóstico") or None
        repositorio.diagnosticar(conexao, ordem_id, tecnico_id, diagnostico)


def _exigir_diagnostico(conexao, ordem):
    if ordem["tecnico_id"] is None or not ordem["diagnostico"]:
        raise OrdemServicoErro("Informe o técnico e o diagnóstico da OS.")
    _validar_tecnico(conexao, ordem["tecnico_id"])


def _validar_catalogo(conexao, produtos, servicos):
    if produtos and not all(estoque.bloquear_produtos(conexao, produtos).values()):
        raise OrdemServicoErro("Selecione apenas produtos ativos.")
    if not repositorio.servicos_ativos(conexao, servicos):
        raise OrdemServicoErro("Selecione apenas serviços ativos.")


def enviar_orcamento(usuario, ordem_id, revisao, itens):
    _exigir(usuario, gravar=True)
    if not isinstance(itens, (list, tuple)) or not itens or any(not isinstance(i, ItemOrcamento) for i in itens):
        raise OrdemServicoErro("Adicione pelo menos um item válido ao orçamento.")
    itens = [validar_item(i.produto_id, i.servico_id, i.quantidade, i.preco_unitario, i.custo_unitario,
                          i.desconto) for i in itens]
    if sum(i.total for i in itens) > MAX_VALOR:
        raise OrdemServicoErro("O total excede o limite de um título financeiro.")
    with _operacao(usuario, ordem_id, ("em_diagnostico",)) as (conexao, ordem):
        _exigir_revisao(ordem, revisao)
        _exigir_diagnostico(conexao, ordem)
        if repositorio.itens(conexao, ordem_id):
            raise OrdemServicoErro("A OS já possui itens definitivos. Verifique o histórico.")
        _validar_catalogo(conexao, [i.produto_id for i in itens if i.produto_id is not None],
                          [i.servico_id for i in itens if i.servico_id is not None])
        repositorio.inserir_itens(conexao, ordem_id, itens)
        _transicionar(conexao, ordem, usuario, "aguardando_aprovacao")


def aprovar(usuario, ordem_id, *, confirmado=False):
    with _operacao(usuario, ordem_id, ("aguardando_aprovacao",)) as (conexao, ordem):
        if confirmado is not True:
            raise OrdemServicoErro("Confirme a aprovação comunicada pelo cliente.")
        _exigir_diagnostico(conexao, ordem)
        if not repositorio.itens(conexao, ordem_id):
            raise OrdemServicoErro("A OS não possui orçamento registrado.")
        _transicionar(conexao, ordem, usuario, "em_execucao", "Aprovação comunicada pelo cliente.")


def _normalizar_locais(locais):
    if not isinstance(locais, dict):
        raise OrdemServicoErro("Informe as localizações das peças.")
    return {_inteiro(id_, "o item"): estoque.normalizar_localizacao(local) for id_, local in locais.items()}


def _posicoes(conexao, pecas, locais):
    if locais.keys() != {item["id"] for item in pecas}:
        raise OrdemServicoErro("Informe uma localização existente para cada peça.")
    quantidades = Counter()
    for item in pecas:
        quantidades[item["produto_id"], locais[item["id"]]] += item["quantidade"]
    posicoes = []
    for (produto, local), quantidade in sorted(quantidades.items()):
        saldo, revisao = estoque_db.consultar_posicao(conexao, produto, local)
        if not revisao:
            raise OrdemServicoErro(f"A localização {local} não existe para o produto #{produto}.")
        posicoes.append(vendas.PosicaoSaida(produto, local, quantidade, saldo, revisao))
    return tuple(posicoes)


def conferir_conclusao(usuario, ordem_id, locais):
    _exigir(usuario, gravar=True)
    _inteiro(ordem_id, "a OS")
    with _tratar_banco(), transaction() as conexao:
        locais = _normalizar_locais(locais)
        conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        ordem = repositorio.cabecalho(conexao, ordem_id)
        if ordem is None or ordem["situacao"] != "em_execucao":
            raise OrdemServicoErro("Somente uma OS em execução pode ser conferida.")
        itens = repositorio.itens(conexao, ordem_id)
        if not itens:
            raise OrdemServicoErro("A OS não possui itens registrados.")
        pecas = [item for item in itens if item["produto_id"] is not None]
        return Conferencia(ordem_id, ordem["revisao"], tuple(sorted(locais.items())), _posicoes(conexao, pecas, locais))


def concluir(usuario, ordem_id, conferencia, vencimento=None):
    with _operacao(usuario, ordem_id, ("em_execucao",)) as (conexao, ordem):
        if not isinstance(conferencia, Conferencia) or conferencia.ordem_id != ordem_id:
            raise OrdemServicoErro("Confira a disponibilidade desta OS antes de concluir.")
        _exigir_revisao(ordem, conferencia.revisao)
        _exigir_diagnostico(conexao, ordem)
        itens = repositorio.itens(conexao, ordem_id)
        if not itens or repositorio.movimentos(conexao, ordem_id) or repositorio.titulos(conexao, ordem_id):
            raise OrdemServicoErro("A OS está sem itens ou já possui efeitos operacionais.")
        total = _total(itens)
        if total > MAX_VALOR:
            raise OrdemServicoErro("O total excede o limite de um título financeiro.")
        if total:
            vencimento = _data(vencimento, "o vencimento")
        pecas = [i for i in itens if i["produto_id"] is not None]
        _validar_catalogo(conexao, [i["produto_id"] for i in pecas],
                          [i["servico_id"] for i in itens if i["servico_id"] is not None])
        locais = _normalizar_locais(dict(conferencia.locais))
        posicoes = _posicoes(conexao, pecas, locais)
        for posicao in posicoes:
            if posicao.saldo < posicao.quantidade:
                raise OrdemServicoErro(f"Saldo insuficiente para o produto #{posicao.produto_id} em {posicao.localizacao}.")
        if posicoes != conferencia.posicoes:
            raise OrdemServicoErro("O estoque mudou. Atualize a conferência.")
        for item in pecas:
            estoque.registrar_movimento_comercial(
                conexao, usuario, "ordem_servico", item["id"], item["produto_id"], locais[item["id"]], item["quantidade"],
            )
        if total:
            repositorio.inserir_titulo(conexao, ordem_id, usuario.id, total, vencimento)
        _transicionar(conexao, ordem, usuario, "concluida")
        return total


def entregar(usuario, ordem_id, *, confirmado=False):
    with _operacao(usuario, ordem_id, ("concluida",)) as (conexao, ordem):
        if confirmado is not True:
            raise OrdemServicoErro("Confirme a entrega do equipamento.")
        _transicionar(conexao, ordem, usuario, "entregue")


def _saidas_elegiveis(itens, movimentos):
    pecas = {i["id"]: i for i in itens if i["produto_id"] is not None}
    originais = {}
    itens_movimentados = set()
    for movimento in movimentos:
        if movimento["estorno_de_id"] is not None:
            continue
        item_id = movimento["item_ordem_servico_id"]
        item = pecas.get(item_id)
        if (item is None or item_id in itens_movimentados or movimento["tipo"] != "saida"
                or any(movimento[campo] != item[campo] for campo in ("produto_id", "quantidade"))):
            raise OrdemServicoErro("O histórico contém uma saída incompatível com os itens da OS.")
        originais[movimento["id"]] = movimento
        itens_movimentados.add(item_id)
    if not itens or itens_movimentados != pecas.keys():
        raise OrdemServicoErro("O histórico de saídas da OS está incompleto.")
    # A FK composta vincula o estorno à saída original, com mesma peça, local e quantidade.
    estornados = {m["estorno_de_id"] for m in movimentos if m["estorno_de_id"] is not None}
    return [m for id_, m in originais.items() if id_ not in estornados]


def cancelar(usuario, ordem_id, situacao_conferida, motivo, *, confirmado=False, pecas_recuperadas=False):
    with _operacao(usuario, ordem_id, CANCELAVEIS) as (conexao, ordem):
        if ordem["situacao"] != situacao_conferida:
            raise OrdemServicoErro("A OS mudou. Atualize a consulta antes de cancelar.")
        motivo = _texto(motivo, "uma justificativa", obrigatorio=True)
        if confirmado is not True:
            raise OrdemServicoErro("Confirme o cancelamento da OS.")
        movimentos = repositorio.movimentos(conexao, ordem_id)
        if ordem["situacao"] == "concluida":
            itens = repositorio.itens(conexao, ordem_id)
            saidas = _saidas_elegiveis(itens, movimentos)
            produtos = [i["produto_id"] for i in itens if i["produto_id"] is not None]
            if produtos:
                if pecas_recuperadas is not True:
                    raise OrdemServicoErro("Confirme a recuperação física das peças para devolução ao estoque.")
                estoque.bloquear_produtos(conexao, produtos)
            repositorio.bloquear_titulos(conexao, ordem_id)
            titulos = repositorio.titulos(conexao, ordem_id)
            if any(titulo.get("inconsistente") for titulo in titulos):
                raise OrdemServicoErro("Há histórico financeiro inconsistente. Revise os títulos antes de cancelar.")
            total = _total(itens)
            if len(titulos) != int(total > 0) or any(
                t["tipo"] != "a_receber" or t["valor"] != total for t in titulos
            ):
                raise OrdemServicoErro("Os títulos vinculados são incompatíveis com o total da OS. Revise o histórico financeiro.")
            if any(t["liquidado"] > 0 for t in titulos):
                raise OrdemServicoErro("Há recebimentos financeiros sem estorno. Regularize o financeiro.")
            for movimento in saidas:
                estoque.estornar_movimento_comercial(conexao, usuario, movimento["id"], motivo)
            repositorio.cancelar_titulos(conexao, ordem_id, usuario.id, motivo)
        elif movimentos or repositorio.titulos(conexao, ordem_id):
            raise OrdemServicoErro("A OS já possui efeitos operacionais. Verifique seu histórico.")
        _transicionar(conexao, ordem, usuario, "cancelada", motivo)

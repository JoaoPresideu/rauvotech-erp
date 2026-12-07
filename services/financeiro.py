"""Autorização e operações sobre títulos e movimentações financeiras."""

from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from psycopg import Error

from database import compras, vendas
from database import financeiro as repositorio
from database.connection import DatabaseConnectionError, transaction
from services.autorizacao import UsuarioAutorizado
from services.valores_comerciais import moeda


FUSO = timezone(timedelta(hours=-3))
TIPOS = {"a_pagar": "A pagar", "a_receber": "A receber"}
ORIGENS = {"avulso": "Avulso", "compra": "Compra", "venda": "Venda", "ordem_servico": "Ordem de serviço"}
SITUACOES = {
    "aberto": "Em aberto", "parcial": "Parcialmente liquidado", "liquidado": "Liquidado",
    "cancelado": "Cancelado", "inconsistente": "Histórico inconsistente",
}
NATUREZAS = {"liquidacao": "Liquidação", "estorno": "Estorno"}
MEIOS = ("Dinheiro", "PIX", "Cartão de débito", "Cartão de crédito", "Transferência bancária", "Boleto", "Outros")
ZERO = Decimal("0")


class FinanceiroErro(RuntimeError):
    """Erro financeiro que pode ser exibido ao operador."""


def pode(usuario, *, gravar=False):
    perfis = ("gestor", "administrador") if gravar else ("funcionario", "gestor", "administrador")
    return (
        isinstance(usuario, UsuarioAutorizado)
        and type(usuario.id) is int and 0 < usuario.id < 2**63
        and usuario.perfil in perfis
    )


def _exigir(usuario, *, gravar=False):
    if not pode(usuario, gravar=gravar):
        raise FinanceiroErro("Seu perfil não tem permissão para esta operação financeira.")


def hoje():
    return datetime.now(FUSO).date()


def _inteiro(valor, minimo=1, maximo=2**63 - 1):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise FinanceiroErro("Informe um identificador ou limite de paginação válido.")
    return valor


def _texto(valor, campo, *, obrigatorio=False):
    if not isinstance(valor, str) or "\x00" in valor or (obrigatorio and not valor.strip()):
        raise FinanceiroErro(f"Informe {campo} válido.")
    return valor.strip()


def _opcao(valor, opcoes, *, opcional=False):
    if opcional and valor is None:
        return None
    if not isinstance(valor, str) or valor not in opcoes:
        raise FinanceiroErro("Selecione uma opção financeira válida.")
    return valor


def _data(valor):
    if type(valor) is not date:
        raise FinanceiroErro("Informe uma data válida.")
    return datetime.combine(valor, time.min, FUSO)


def _periodo(inicio, fim):
    inicio = _data(inicio) if inicio is not None else None
    fim = _data(fim) if fim is not None else None
    if inicio is not None and fim is not None and inicio > fim:
        raise FinanceiroErro("A data inicial deve ser anterior ou igual à final.")
    if fim is not None and fim.date() == date.max:
        raise FinanceiroErro("Informe uma data final válida.")
    return inicio, fim + timedelta(days=1) if fim is not None else None


def _valor(valor):
    try:
        valor = moeda(valor, "o valor")
    except ValueError as erro:
        raise FinanceiroErro(str(erro)) from None
    if valor <= ZERO:
        raise FinanceiroErro("Informe um valor maior que zero.")
    return valor


def _confirmar(confirmado):
    if confirmado is not True:
        raise FinanceiroErro("Confirme a operação financeira.")


@contextmanager
def _transacao(*, gravar=False):
    try:
        with transaction() as conexao:
            conexao.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if gravar else
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            yield conexao
    except (DatabaseConnectionError, Error):
        raise FinanceiroErro(
            "Não foi possível confirmar o resultado da operação. Consulte os lançamentos e o histórico antes de tentar novamente."
        ) from None


def _vencimento(titulo, dia):
    vencimento = titulo["vencimento_em"].astimezone(FUSO).date()
    titulo["vencimento"] = None
    if titulo["pendente"] > ZERO and titulo["situacao"] != "inconsistente":
        titulo["vencimento"] = "Vencido" if vencimento < dia else "Vence hoje" if vencimento == dia else "A vencer"
    return titulo


def listar(usuario, *, id=None, descricao="", contraparte="", tipo=None, situacao=None, origem=None,
           competencia=(None, None), vencimento=(None, None), vencidos=False, cancelados=False,
           limite=26, deslocamento=0):
    _exigir(usuario)
    dia = hoje()
    competencia_inicio, competencia_fim = _periodo(*competencia)
    vencimento_inicio, vencimento_fim = _periodo(*vencimento)
    if type(vencidos) is not bool or type(cancelados) is not bool:
        raise FinanceiroErro("Informe filtros válidos para vencimento e cancelamento.")
    filtros = dict(
        id=_inteiro(id) if id is not None else None,
        descricao=_texto(descricao, "um termo para descrição"),
        contraparte=_texto(contraparte, "um termo para contraparte"),
        tipo=_opcao(tipo, TIPOS, opcional=True), situacao=_opcao(situacao, SITUACOES, opcional=True),
        origem=_opcao(origem, ORIGENS, opcional=True),
        competencia_inicio=competencia_inicio, competencia_fim=competencia_fim,
        vencimento_inicio=vencimento_inicio, vencimento_fim=vencimento_fim,
        hoje=_data(dia), vencidos=vencidos, cancelados=cancelados or situacao == "cancelado",
    )
    limite, deslocamento = _inteiro(limite, maximo=101), _inteiro(deslocamento, minimo=0)
    with _transacao() as conexao:
        return [_vencimento(titulo, dia) for titulo in repositorio.listar(conexao, filtros, limite, deslocamento)]


def _titulo(conexao, titulo_id):
    titulo = repositorio.consultar(conexao, titulo_id)
    if titulo is None:
        raise FinanceiroErro("Título financeiro não encontrado.")
    return titulo


def consultar(usuario, titulo_id):
    _exigir(usuario)
    titulo_id = _inteiro(titulo_id)
    with _transacao() as conexao:
        return _vencimento(_titulo(conexao, titulo_id), hoje())


def consultar_detalhe(usuario, titulo_id, *, limite=26, deslocamento=0):
    _exigir(usuario)
    titulo_id = _inteiro(titulo_id)
    limite, deslocamento = _inteiro(limite, maximo=101), _inteiro(deslocamento, minimo=0)
    with _transacao() as conexao:
        titulo = _vencimento(_titulo(conexao, titulo_id), hoje())
        movimentos = repositorio.listar_movimentos(
            conexao, _filtros_movimentos(id=titulo_id), limite, deslocamento,
        )
        return titulo, movimentos


def _filtros_movimentos(*, id=None, periodo=(None, None), tipo=None, natureza=None, meio=None,
                        origem=None, busca=""):
    inicio, fim = _periodo(*periodo)
    return dict(
        id=_inteiro(id) if id is not None else None, inicio=inicio, fim=fim,
        tipo=_opcao(tipo, TIPOS, opcional=True), natureza=_opcao(natureza, NATUREZAS, opcional=True),
        meio=_opcao(meio, MEIOS, opcional=True), origem=_opcao(origem, ORIGENS, opcional=True),
        busca=_texto(busca, "um termo para pesquisa"),
    )


def listar_movimentos(usuario, *, id=None, periodo=(None, None), tipo=None, natureza=None, meio=None,
                     origem=None, busca="", limite=26, deslocamento=0):
    _exigir(usuario)
    filtros = _filtros_movimentos(id=id, periodo=periodo, tipo=tipo, natureza=natureza,
                                 meio=meio, origem=origem, busca=busca)
    limite, deslocamento = _inteiro(limite, maximo=101), _inteiro(deslocamento, minimo=0)
    with _transacao() as conexao:
        return repositorio.listar_movimentos(conexao, filtros, limite, deslocamento)


def criar(usuario, tipo, descricao, valor, competencia, vencimento, *, cliente=None, fornecedor=None,
          confirmado=False):
    _exigir(usuario, gravar=True)
    _confirmar(confirmado)
    tipo = _opcao(tipo, TIPOS)
    descricao = _texto(descricao, "uma descrição", obrigatorio=True)
    valor = _valor(valor)
    competencia, vencimento = _data(competencia), _data(vencimento)
    if (cliente is not None and tipo != "a_receber") or (fornecedor is not None and tipo != "a_pagar"):
        raise FinanceiroErro("Selecione cliente para conta a receber ou fornecedor para conta a pagar.")
    with _transacao(gravar=True) as conexao:
        if cliente is not None and not vendas.cliente_ativo(conexao, _inteiro(cliente)):
            raise FinanceiroErro("Selecione um cliente ativo.")
        if fornecedor is not None and not compras.fornecedor_ativo(conexao, _inteiro(fornecedor)):
            raise FinanceiroErro("Selecione um fornecedor ativo.")
        return repositorio.inserir_titulo(
            conexao, usuario.id, tipo, descricao, valor, competencia, vencimento, cliente, fornecedor,
        )


def _bloquear_ativo(conexao, titulo_id):
    if not repositorio.bloquear(conexao, titulo_id):
        raise FinanceiroErro("Título financeiro não encontrado.")
    titulo = _titulo(conexao, titulo_id)
    saldo = titulo["liquidado"]
    if (titulo["situacao"] == "inconsistente" or not ZERO <= saldo <= titulo["valor"]
            or (titulo["cancelado_em"] is not None and saldo != ZERO)):
        raise FinanceiroErro("Histórico financeiro inconsistente. Solicite a revisão do título.")
    if titulo["cancelado_em"] is not None:
        raise FinanceiroErro("O título foi cancelado.")
    return titulo


def liquidar(usuario, titulo_id, valor, meio, revisao, *, confirmado=False):
    _exigir(usuario, gravar=True)
    _confirmar(confirmado)
    titulo_id, revisao = _inteiro(titulo_id), _inteiro(revisao, minimo=0)
    valor, meio = _valor(valor), _opcao(meio, MEIOS)
    with _transacao(gravar=True) as conexao:
        titulo = _bloquear_ativo(conexao, titulo_id)
        if titulo["revisao"] != revisao:
            raise FinanceiroErro("O histórico mudou. Confira o título antes de registrar a liquidação.")
        if titulo["pendente"] == ZERO:
            raise FinanceiroErro("O título já está integralmente liquidado.")
        if valor > titulo["pendente"]:
            raise FinanceiroErro("O valor excede o saldo pendente.")
        return repositorio.inserir_movimento(conexao, titulo_id, usuario.id, "liquidacao", valor, meio)


def estornar(usuario, movimento_id, motivo, *, confirmado=False):
    _exigir(usuario, gravar=True)
    _confirmar(confirmado)
    movimento_id = _inteiro(movimento_id)
    motivo = _texto(motivo, "um motivo", obrigatorio=True)
    with _transacao(gravar=True) as conexao:
        titulo_id = repositorio.titulo_do_movimento(conexao, movimento_id)
        if titulo_id is None:
            raise FinanceiroErro("Movimento financeiro não encontrado.")
        titulo = _bloquear_ativo(conexao, titulo_id)
        movimento = repositorio.movimento(conexao, movimento_id)
        if movimento is None or movimento["lancamento_id"] != titulo_id or movimento["natureza"] != "liquidacao":
            raise FinanceiroErro("Selecione uma liquidação para estornar.")
        if movimento["estornado_por"] is not None:
            raise FinanceiroErro("A liquidação já foi estornada.")
        if movimento["valor"] > titulo["liquidado"]:
            raise FinanceiroErro("O estorno excede o total efetivamente liquidado.")
        return repositorio.inserir_movimento(
            conexao, titulo_id, usuario.id, "estorno", movimento["valor"], movimento["meio"], motivo, movimento_id,
        )


def cancelar(usuario, titulo_id, motivo, *, confirmado=False):
    _exigir(usuario, gravar=True)
    _confirmar(confirmado)
    titulo_id = _inteiro(titulo_id)
    motivo = _texto(motivo, "um motivo", obrigatorio=True)
    with _transacao(gravar=True) as conexao:
        titulo = _bloquear_ativo(conexao, titulo_id)
        if titulo["origem"] != "avulso":
            modulo = {"compra": "Compras", "venda": "Vendas", "ordem_servico": "Ordens de Serviço"}[titulo["origem"]]
            raise FinanceiroErro(f"Realize o cancelamento no módulo {modulo}.")
        if titulo["liquidado"] != ZERO:
            raise FinanceiroErro("Estorne as liquidações efetivas antes de cancelar.")
        repositorio.cancelar(conexao, titulo_id, usuario.id, motivo)


def _liquidos(linha):
    linha["recebimentos_liquidos"] = linha["recebimentos_brutos"] - linha["estornos_recebimentos"]
    linha["pagamentos_liquidos"] = linha["pagamentos_brutos"] - linha["estornos_pagamentos"]
    linha["saldo_periodo"] = linha["recebimentos_liquidos"] - linha["pagamentos_liquidos"]
    return linha


def resumo(usuario, inicio, fim, *, com_diario=True):
    _exigir(usuario)
    inicio, fim = _periodo(inicio, fim)
    if inicio is None or fim is None:
        raise FinanceiroErro("Informe o início e o fim do período.")
    with _transacao() as conexao:
        posicao = {linha["tipo"]: linha for linha in repositorio.posicao(conexao, _data(hoje()))}
        if any(linha["inconsistentes"] for linha in posicao.values()):
            raise FinanceiroErro("Há títulos com histórico inconsistente. Revise-os na consulta de contas.")
        competencia = {linha["tipo"]: linha for linha in repositorio.competencia(conexao, inicio, fim)}
        caixa, dias = repositorio.fluxo(conexao, inicio, fim, com_diario=com_diario)
        _liquidos(caixa)
        caixa["saldo_inicial"] = caixa["anterior"]
        caixa["saldo_final"] = caixa["saldo_inicial"] + caixa["saldo_periodo"]
        return dict(posicao=posicao, competencia=competencia, caixa=caixa, dias=[_liquidos(dia) for dia in dias])

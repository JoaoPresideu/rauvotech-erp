"""Regras de estoque e operações reutilizáveis em transações comerciais."""

from contextlib import contextmanager

from psycopg import Error, errors
from psycopg.pq import TransactionStatus

from database import estoque as repositorio
from database.connection import DatabaseConnectionError, transaction
from services.autorizacao import UsuarioAutorizado


class EstoqueErro(RuntimeError):
    """Erro de estoque que pode ser exibido ao operador."""


MAX_QUANTIDADE = 2**31 - 1
_PERFIS_ESCRITA = {"administrador", "gestor"}
_PERFIS_LEITURA = _PERFIS_ESCRITA | {"funcionario"}
_INVERTER_AJUSTE = {"ajuste_entrada": "ajuste_saida", "ajuste_saida": "ajuste_entrada"}
_INVERTER_COMERCIAL = {"entrada": "saida", "saida": "entrada"}
_ORIGENS_COMERCIAIS = {
    "compra": ("entrada", "item_compra_id"),
    "venda": ("saida", "item_venda_id"),
    "ordem_servico": ("saida", "item_ordem_servico_id"),
}


def pode(usuario, *, movimentar=False):
    perfis = _PERFIS_ESCRITA if movimentar else _PERFIS_LEITURA
    return isinstance(usuario, UsuarioAutorizado) and usuario.perfil in perfis


def _exigir(usuario, *, movimentar=False):
    if not pode(usuario, movimentar=movimentar):
        raise EstoqueErro("Seu perfil não tem permissão para esta operação de estoque.")


def _inteiro(valor, campo, *, minimo=1, maximo=2**63 - 1):
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise EstoqueErro(f"Informe {campo} como inteiro entre {minimo} e {maximo}.")
    return valor


def _texto(valor, campo, *, obrigatorio=True):
    if not isinstance(valor, str) or "\x00" in valor or (obrigatorio and not valor.strip()):
        raise EstoqueErro(f"Informe {campo} válido.")
    return valor.strip()


def normalizar_localizacao(localizacao):
    return _texto(localizacao, "um código de localização").upper()


@contextmanager
def _tratar_banco():
    try:
        yield
    except (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable):
        raise EstoqueErro("Houve uma operação concorrente. Consulte o saldo e tente novamente.") from None
    except errors.UniqueViolation:
        raise EstoqueErro("A movimentação já foi registrada ou estornada. Consulte o histórico.") from None
    except (errors.IntegrityError, errors.NumericValueOutOfRange):
        raise EstoqueErro("Os dados ou vínculos da movimentação são inválidos.") from None
    except (DatabaseConnectionError, Error):
        raise EstoqueErro("Não foi possível confirmar o resultado da operação. Consulte o saldo e o histórico antes de repetir.") from None


def listar_saldos(usuario, busca="", *, criticos=False, ativos=False, limite=26, deslocamento=0):
    _exigir(usuario)
    with _tratar_banco():
        return repositorio.listar_saldos(_texto(busca, "um termo", obrigatorio=False), criticos, ativos,
                                        limite, deslocamento)


def listar_locais(usuario, produto_id):
    _exigir(usuario)
    with _tratar_banco():
        return repositorio.listar_locais(_inteiro(produto_id, "o produto"))


def listar_locais_em_lote(usuario, produto_ids):
    _exigir(usuario)
    ids = sorted({_inteiro(produto_id, "o produto") for produto_id in produto_ids})
    locais = {produto_id: [] for produto_id in ids}
    if ids:
        with _tratar_banco():
            for linha in repositorio.listar_locais_em_lote(ids):
                locais[linha["produto_id"]].append({"localizacao": linha["localizacao"], "saldo": linha["saldo"]})
    return locais


def listar_historico(usuario, produto_id=None, *, limite=26, deslocamento=0):
    _exigir(usuario)
    if produto_id is not None:
        _inteiro(produto_id, "o produto")
    with _tratar_banco():
        return repositorio.listar_historico(produto_id, limite, deslocamento)


def consultar_posicao(usuario, produto_id, localizacao):
    _exigir(usuario)
    produto_id = _inteiro(produto_id, "o produto")
    localizacao = normalizar_localizacao(localizacao)
    with _tratar_banco(), transaction() as conexao:
        return repositorio.consultar_posicao(conexao, produto_id, localizacao)


def bloquear_produtos(conexao, produto_ids):
    """Adquire bloqueios em ordem de ID na transação aberta pelo chamador."""
    ids = sorted({_inteiro(produto_id, "o produto") for produto_id in produto_ids})
    if conexao.autocommit and conexao.info.transaction_status != TransactionStatus.INTRANS:
        raise EstoqueErro("Abra uma transação antes de movimentar o estoque.")
    if conexao.execute("SHOW transaction_isolation").fetchone()[0] != "read committed":
        raise EstoqueErro("A movimentação exige uma transação com isolamento READ COMMITTED.")
    produtos = repositorio.bloquear_produtos(conexao, ids)
    if len(produtos) != len(ids):
        raise EstoqueErro("Produto não encontrado.")
    return produtos


def _saldo_bloqueado(conexao, produto_id, localizacao, *, aceitar_inativo=False):
    produtos = bloquear_produtos(conexao, [produto_id])
    if not produtos[produto_id] and not aceitar_inativo:
        raise EstoqueErro("O produto está inativo.")
    # Consulta separada do bloqueio para obter um snapshot após a espera.
    return repositorio.consultar_posicao(conexao, produto_id, localizacao)


def _gravar(conexao, usuario, produto_id, localizacao, tipo, quantidade, saldo, **dados):
    variacao = quantidade if tipo in ("entrada", "ajuste_entrada") else -quantidade
    if saldo + variacao < 0:
        raise EstoqueErro(f"A movimentação deixaria o saldo negativo neste local. Saldo atual: {saldo}.")
    return repositorio.inserir(conexao, produto_id, usuario.id, localizacao, tipo, quantidade, **dados)


def registrar_ajuste(usuario, produto_id, localizacao, sentido, quantidade, motivo):
    _exigir(usuario, movimentar=True)
    produto_id = _inteiro(produto_id, "o produto")
    localizacao = normalizar_localizacao(localizacao)
    quantidade = _inteiro(quantidade, "a quantidade", maximo=MAX_QUANTIDADE)
    motivo = _texto(motivo, "um motivo")
    if sentido not in ("entrada", "saida"):
        raise EstoqueErro("Selecione entrada ou saída.")
    with _tratar_banco(), transaction() as conexao:
        saldo, _ = _saldo_bloqueado(conexao, produto_id, localizacao)
        return _gravar(conexao, usuario, produto_id, localizacao, f"ajuste_{sentido}", quantidade, saldo,
                       motivo=motivo)


def registrar_inventario(usuario, produto_id, localizacao, contada, motivo, revisao):
    _exigir(usuario, movimentar=True)
    produto_id = _inteiro(produto_id, "o produto")
    localizacao = normalizar_localizacao(localizacao)
    contada = _inteiro(contada, "a quantidade contada", minimo=0, maximo=MAX_QUANTIDADE)
    revisao = _inteiro(revisao, "a referência da contagem", minimo=0)
    motivo = _texto(motivo, "um motivo")
    with _tratar_banco(), transaction() as conexao:
        saldo, revisao_atual = _saldo_bloqueado(conexao, produto_id, localizacao)
        if revisao != revisao_atual:
            raise EstoqueErro("Houve movimentações após a consulta. Atualize o saldo e refaça a conferência.")
        diferenca = contada - saldo
        if diferenca == 0:
            return None
        quantidade = _inteiro(abs(diferenca), "a diferença do inventário", maximo=MAX_QUANTIDADE)
        tipo = "ajuste_entrada" if diferenca > 0 else "ajuste_saida"
        return _gravar(conexao, usuario, produto_id, localizacao, tipo, quantidade, saldo,
                       motivo=motivo, quantidade_contada=contada)


def estornar_ajuste(usuario, movimento_id, motivo):
    _exigir(usuario, movimentar=True)
    movimento_id = _inteiro(movimento_id, "a movimentação")
    motivo = _texto(motivo, "um motivo")
    with _tratar_banco(), transaction() as conexao:
        return _estornar(conexao, usuario, movimento_id, motivo, _INVERTER_AJUSTE)


def _estornar(conexao, usuario, movimento_id, motivo, tipos):
    original = repositorio.buscar_movimento(conexao, movimento_id)
    if original is None or original["tipo"] not in tipos or original["estorno_de_id"] is not None:
        raise EstoqueErro("Selecione uma movimentação original do tipo permitido para estornar.")
    produto_id, localizacao = original["produto_id"], original["localizacao"]
    saldo, _ = _saldo_bloqueado(conexao, produto_id, localizacao, aceitar_inativo=True)
    if repositorio.buscar_movimento(conexao, movimento_id)["estornada"]:
        raise EstoqueErro("Esta movimentação já foi estornada.")
    return _gravar(conexao, usuario, produto_id, localizacao, tipos[original["tipo"]],
                   original["quantidade"], saldo, motivo=motivo, estorno_de_id=movimento_id)


def registrar_movimento_comercial(conexao, usuario, origem, item_id, produto_id, localizacao, quantidade):
    """Grava na transação do documento. O chamador valida situação e limites do item."""
    _exigir(usuario, movimentar=True)
    if not isinstance(origem, str) or origem not in _ORIGENS_COMERCIAIS:
        raise EstoqueErro("Origem comercial inválida.")
    tipo, campo_item = _ORIGENS_COMERCIAIS[origem]
    item_id = _inteiro(item_id, "o item comercial")
    produto_id = _inteiro(produto_id, "o produto")
    localizacao = normalizar_localizacao(localizacao)
    quantidade = _inteiro(quantidade, "a quantidade", maximo=MAX_QUANTIDADE)
    with _tratar_banco():
        saldo, _ = _saldo_bloqueado(conexao, produto_id, localizacao)
        return _gravar(conexao, usuario, produto_id, localizacao, tipo, quantidade, saldo,
                       **{campo_item: item_id})


def estornar_movimento_comercial(conexao, usuario, movimento_id, motivo):
    """Estorna na transação do documento. O chamador valida o vínculo com a origem."""
    _exigir(usuario, movimentar=True)
    movimento_id = _inteiro(movimento_id, "a movimentação")
    motivo = _texto(motivo, "um motivo")
    with _tratar_banco():
        return _estornar(conexao, usuario, movimento_id, motivo, _INVERTER_COMERCIAL)

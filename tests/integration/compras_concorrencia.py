"""Migração, permissões e fluxo de Compras em PostgreSQL local descartável, sem DSN."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from queue import Queue
from threading import Event, current_thread, main_thread
from unittest.mock import patch

from psycopg import errors
from psycopg.rows import dict_row

from database.estoque import consultar_posicao
from services import compras, estoque
from tests.integration import estoque_concorrencia as cluster


def testar_instalacao_nova(conectar):
    with conectar() as admin:
        admin.execute((cluster.RAIZ / "database/schema.sql").read_text(encoding="utf-8"))
        admin.execute((cluster.RAIZ / "database/permissions.sql").read_text(encoding="utf-8"))
        verificar_permissoes(admin)
        verificar_restricao_auditoria(admin, True)
        usuario, produto, _ = cluster.preparar_dados(admin)
        fornecedor = admin.execute(
            "INSERT INTO rauvotech.fornecedores (nome) VALUES (%s) RETURNING id",
            ("Fornecedor descartável",),
        ).fetchone()[0]
        produto2 = admin.execute("""
            INSERT INTO rauvotech.produtos (categoria_id, sku, nome, preco_venda)
            SELECT categoria_id, %s, %s, 1 FROM rauvotech.produtos WHERE id = %s RETURNING id
            """, ("TESTE-COMPRAS", "Segundo produto descartável", produto)).fetchone()[0]

    manter_bloqueio = Event()
    liberar = Event()
    pids = Queue()

    @contextmanager
    def transacao():
        with conectar(aplicacao=True) as conexao, conexao.transaction():
            if current_thread() is not main_thread():
                pids.put(conexao.info.backend_pid)
            yield conexao

    def receber(revisao, quantidades, local="A01"):
        return compras.receber(usuario, compra_id, revisao, quantidades, local, date(2026, 12, 20))

    def estado():
        detalhe = compras.consultar(usuario, compra_id)
        with conectar(aplicacao=True) as conexao:
            saldo = consultar_posicao(conexao, produto, "A01")
        return detalhe, saldo

    atualizar = compras.repositorio.atualizar_recebimento

    def atualizar_e_aguardar(*args):
        atualizar(*args)
        manter_bloqueio.set()
        cluster.exigir(liberar.wait(12), "Prazo excedido aguardando a segunda conexão.")

    with patch.object(compras, "transaction", transacao), patch.object(estoque, "transaction", transacao):
        compra_id = compras.registrar(usuario, fornecedor, [
            compras.validar_item(produto, 3, "10.00", "1.00"),
            compras.validar_item(produto2, 1, "5.00", "0.00"),
        ], "NF-LOCAL")
        inicial, saldo = estado()
        item, item2 = [linha["id"] for linha in inicial["itens"]]
        cluster.exigir(saldo == (0, 0) and not inicial["titulos"], "Pedido teve efeitos indevidos.")
        verificar_filtros(usuario, compra_id, inicial)
        with conectar(aplicacao=True) as aplicacao:
            verificar_escritas_proibidas(aplicacao)

        with patch.object(compras.repositorio, "atualizar_recebimento", atualizar_e_aguardar):
            with ThreadPoolExecutor(max_workers=2) as executor:
                primeira = executor.submit(receber, 0, {item: 1})
                try:
                    pid1 = pids.get(timeout=10)
                    cluster.exigir(manter_bloqueio.wait(10), "O primeiro recebimento não chegou ao commit.")
                    segunda = executor.submit(receber, 0, {item: 1})
                    pid2 = pids.get(timeout=10)
                    with conectar() as observador:
                        prazo = time.monotonic() + 10
                        while pid1 not in observador.execute("SELECT pg_blocking_pids(%s)", (pid2,)).fetchone()[0]:
                            cluster.exigir(time.monotonic() < prazo and not segunda.done(),
                                           "A segunda conexão não aguardou o bloqueio da compra.")
                            time.sleep(0.05)
                finally:
                    liberar.set()
                cluster.exigir(primeira.result(timeout=15) == Decimal("9.67"), "Valor inicial incorreto.")
                try:
                    segunda.result(timeout=15)
                except compras.CompraErro as erro:
                    cluster.exigir("histórico mudou" in str(erro), "A concorrência falhou por outro motivo.")
                else:
                    raise RuntimeError("O recebimento reenviado foi gravado.")

        parcial, saldo = estado()
        cluster.exigir(parcial["situacao"] == "recebida_parcialmente" and parcial["recebida_em"] is None
                       and parcial["revisao"] == 1 and saldo == (1, 1) and len(parcial["titulos"]) == 1,
                       "Estado parcial inválido ou recebimento duplicado.")

        registrar_movimento = estoque.registrar_movimento_comercial

        def registrar_com_falha(conexao, usuario, origem, item_id, produto_id, localizacao, quantidade):
            if item_id == item2:
                raise estoque.EstoqueErro("Falha simulada após a primeira entrada")
            return registrar_movimento(conexao, usuario, origem, item_id, produto_id, localizacao, quantidade)

        with patch.object(estoque, "registrar_movimento_comercial", registrar_com_falha):
            try:
                receber(1, {item: 2, item2: 1})
            except compras.CompraErro as erro:
                cluster.exigir("Falha simulada" in str(erro), "Falha inesperada de estoque.")
            else:
                raise RuntimeError("O recebimento prosseguiu após falha de estoque.")
        cluster.exigir(estado() == (parcial, saldo), "Falha do Estoque deixou efeitos parciais.")

        inserir = compras.repositorio.inserir_titulo

        def titulo_invalido(conexao, id_, usuario_id, valor, vencimento):
            inserir(conexao, id_, usuario_id, Decimal("0"), vencimento)

        with patch.object(compras.repositorio, "inserir_titulo", titulo_invalido):
            try:
                receber(1, {item: 2, item2: 1})
            except compras.CompraErro:
                pass
            else:
                raise RuntimeError("O PostgreSQL aceitou um título de valor zero.")

        depois, saldo_depois = estado()
        cluster.exigir(depois == parcial and saldo_depois == saldo,
                       "Falha do Financeiro deixou efeitos parciais.")
        cluster.exigir(receber(1, {item: 2, item2: 1}, "B01") == Decimal("24.33"), "Valor final incorreto.")
        final, saldo = estado()
        cluster.exigir(final["situacao"] == "recebida" and final["recebida_em"] is not None
                       and saldo == (1, 1) and final["revisao"] == 3
                       and sum(t["valor"] for t in final["titulos"]) == final["total"] == Decimal("34"),
                       "A conclusão não reconciliou estoque, itens e títulos.")

        # O Financeiro futuro deve usar o mesmo bloqueio de título para suas gravações.
        titulo = final["titulos"][0]
        with conectar(aplicacao=True) as conexao, conexao.transaction():
            conexao.execute("SELECT id FROM rauvotech.lancamentos_financeiros WHERE id = %s FOR UPDATE",
                            (titulo["id"],))
            liquidacao = conexao.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras (lancamento_id, usuario_id, natureza, valor, meio)
                VALUES (%s, %s, 'liquidacao', %s, 'teste local') RETURNING id
                """, (titulo["id"], usuario.id, titulo["valor"])).fetchone()[0]
        com_pagamento = estado()
        try:
            compras.cancelar(usuario, compra_id, 3, "Teste local", confirmado=True)
        except compras.CompraErro as erro:
            cluster.exigir("pagamentos sem estorno" in str(erro), "A liquidação não bloqueou o cancelamento.")
        else:
            raise RuntimeError("Um pagamento efetivo foi ignorado.")
        cluster.exigir(estado() == com_pagamento, "A recusa por liquidação deixou efeitos parciais.")
        with conectar(aplicacao=True) as conexao, conexao.transaction():
            conexao.execute("SELECT id FROM rauvotech.lancamentos_financeiros WHERE id = %s FOR UPDATE",
                            (titulo["id"],))
            conexao.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras
                    (lancamento_id, usuario_id, natureza, valor, meio, estorno_de_id, motivo)
                VALUES (%s, %s, 'estorno', %s, 'teste local', %s, 'Teste de integração')
                """, (titulo["id"], usuario.id, titulo["valor"], liquidacao))

        ajuste = estoque.registrar_ajuste(usuario, produto, "B01", "saida", 1, "Consumo em B01")
        antes_da_tentativa = estado()
        # A entrada de A01 é estornada primeiro. A de B01 falha por falta de saldo.
        esperar_erro_compra("saldo negativo", compras.cancelar, usuario, compra_id, 3, "Teste local",
                            confirmado=True)
        cluster.exigir(estado() == antes_da_tentativa, "A falha em B01 deixou estorno parcial em A01.")
        estoque.estornar_ajuste(usuario, ajuste, "Reposição em B01")

        antes = compras.consultar(usuario, compra_id)
        compras.cancelar(usuario, compra_id, 3, "Teste local", confirmado=True)
        verificar_cancelamento(compras.consultar(usuario, compra_id), antes, usuario, "Teste local")
        with conectar(aplicacao=True) as conexao:
            for produto_id, local in ((produto, "A01"), (produto, "B01"), (produto2, "B01")):
                cluster.exigir(consultar_posicao(conexao, produto_id, local)[0] == 0,
                               "O estorno não recompôs o saldo do local de recebimento.")
            cluster.exigir(conexao.execute("""
                SELECT natureza FROM rauvotech.movimentacoes_financeiras
                WHERE lancamento_id = %s ORDER BY id
                """, (titulo["id"],)).fetchall() == [("liquidacao",), ("estorno",)],
                "A liquidação ou seu estorno deixou de constar no histórico.")
        cancelada = estado()
        esperar_erro_compra("situação atual", compras.cancelar, usuario, compra_id,
                            cancelada[0]["revisao"], "Duplicado", confirmado=True)
        cluster.exigir(estado() == cancelada, "O segundo cancelamento deixou efeitos.")
        verificar_regras_auditoria(conectar, usuario, fornecedor)

    print("Instalação nova: recebimentos concorrentes, rollback, liquidação e cancelamento integral aprovados.")


def testar(conectar):
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app")
        admin.execute("CREATE DATABASE compras_legado")
    testar_instalacao_nova(conectar)

    def conectar_legado(*, aplicacao=False):
        return conectar(aplicacao=aplicacao, banco="compras_legado")

    testar_instalacao_legada(conectar_legado)

def executar_sql(conexao, arquivo):
    return conexao.execute((cluster.RAIZ / "database" / arquivo).read_text(encoding="utf-8-sig"))


def verificar_permissoes(admin):
    esperadas = {
        "compras": {"situacao", "recebida_em", "cancelada_em", "cancelada_por", "motivo_cancelamento"},
        "lancamentos_financeiros": {"cancelado_em", "cancelado_por", "motivo_cancelamento"},
        "itens_compra": set(),
        "movimentacoes_financeiras": set(),
        "movimentacoes_estoque": set(),
    }
    with admin.cursor(row_factory=dict_row) as cursor:
        cursor.execute((cluster.RAIZ / "database/compras_verificar_permissoes.sql").read_text(encoding="utf-8-sig"))
        verificadas = set()
        for linha in cursor.fetchall():
            cluster.exigir(not any(linha[chave] for chave in (
                "e_proprietario", "e_superusuario", "pode_atualizar_tabela", "pode_excluir", "pode_truncar",
            )), f"Permissão excessiva em {linha['tabela']}.")
            if linha["papel"] == "rauvotech_app":
                cluster.exigir(linha["pode_ler"] and linha["pode_inserir"]
                               and set(linha["colunas_atualizaveis"]) == esperadas[linha["tabela"]],
                               f"Permissões incorretas em {linha['tabela']}.")
                verificadas.add(linha["tabela"])
        cluster.exigir(verificadas == esperadas.keys(), "Faltam tabelas na verificação.")
        cluster.exigir(cursor.nextset(), "Falta a consulta de pré-requisitos dos bloqueios.")
        bloqueios = cursor.fetchall()
        cluster.exigir(len(bloqueios) == 4 and all(linha["pode_bloquear"] for linha in bloqueios),
                       "Faltam privilégios de bloqueio de linha.")


def verificar_escritas_proibidas(conexao):
    for tabela, colunas in (
        ("itens_compra", ("custo_unitario", "quantidade", "desconto")),
        ("compras", ("fornecedor_id", "referencia_documento")),
        ("lancamentos_financeiros", ("valor", "vencimento_em")),
        ("movimentacoes_financeiras", ("valor", "motivo")),
        ("movimentacoes_estoque", ("quantidade", "motivo")),
    ):
        comandos = [f"UPDATE rauvotech.{tabela} SET {c} = {c} WHERE false" for c in colunas]
        comandos.extend((f"DELETE FROM rauvotech.{tabela} WHERE false", f"TRUNCATE rauvotech.{tabela}"))
        for comando in comandos:
            try:
                with conexao.transaction(force_rollback=True):
                    conexao.execute(comando)
            except errors.InsufficientPrivilege:
                continue
            raise RuntimeError(f"Escrita direta permitida indevidamente em {tabela}: {comando}")


def esperar_erro_compra(trecho, operacao, *args, **kwargs):
    try:
        operacao(*args, **kwargs)
    except compras.CompraErro as erro:
        cluster.exigir(trecho in str(erro), f"Falha inesperada: {erro}")
    else:
        raise RuntimeError(f"{operacao.__name__} deveria falhar com {trecho!r}.")


def verificar_cancelamento(cancelada, antes, usuario, justificativa):
    cluster.exigir(
        cancelada["situacao"] == "cancelada" and cancelada["cancelada_em"] >= antes["criada_em"]
        and cancelada["cancelada_por"] == usuario.id and cancelada["motivo_cancelamento"] == justificativa
        and cancelada["recebida_em"] == antes["recebida_em"] and cancelada["total"] == antes["total"],
        "Cabeçalho cancelado perdeu informação ou não tem auditoria.",
    )
    campos = ("id", "produto_id", "quantidade", "custo_unitario", "desconto", "total")
    cluster.exigir(
        [tuple(i[c] for c in campos) for i in cancelada["itens"]]
        == [tuple(i[c] for c in campos) for i in antes["itens"]]
        and all(i["recebida"] == 0 for i in cancelada["itens"]),
        "Itens históricos mudaram ou ficaram recebimentos sem estorno.",
    )
    originais = [m for m in cancelada["movimentos"] if m["estorno_de_id"] is None]
    estornos = {m["estorno_de_id"]: m for m in cancelada["movimentos"] if m["estorno_de_id"] is not None}
    cluster.exigir(originais == antes["movimentos"] and len(originais) == len(estornos),
                   "Movimentos originais não foram preservados ou faltou estorno.")
    for original in originais:
        estorno = estornos[original["id"]]
        cluster.exigir(
            all(estorno[c] == original[c] for c in ("produto_id", "localizacao", "quantidade"))
            and estorno["tipo"] == "saida" and estorno["usuario_id"] == usuario.id
            and estorno["motivo"] == justificativa,
            "Estorno com local, quantidade ou auditoria incorretos.",
        )
    cluster.exigir(
        [(t["id"], t["valor"], t["vencimento_em"]) for t in cancelada["titulos"]]
        == [(t["id"], t["valor"], t["vencimento_em"]) for t in antes["titulos"]],
        "Títulos históricos mudaram no cancelamento.",
    )
    for titulo in cancelada["titulos"]:
        cluster.exigir(titulo["cancelado_em"] >= titulo["criado_em"] and titulo["liquidado"] == 0
                       and titulo["motivo_cancelamento"] == justificativa
                       and titulo["responsavel_cancelamento"] == usuario.nome,
                       "Cancelamento ou auditoria do título incorretos.")


def verificar_restricao_auditoria(admin, validada):
    resultado = admin.execute("""
        SELECT convalidated FROM pg_constraint
        WHERE conrelid = 'rauvotech.compras'::regclass AND conname = 'compras_cancelamento_auditado'
        """).fetchone()
    cluster.exigir(resultado == (validada,), "Estado de validação da restrição de auditoria incorreto.")


def verificar_regras_auditoria(conectar, usuario, fornecedor):
    com_cancelamento = "situacao = 'cancelada', cancelada_em = clock_timestamp()"
    for alteracao, params, erro in (
        (com_cancelamento, (), errors.CheckViolation),
        (com_cancelamento + ", cancelada_por = %s, motivo_cancelamento = %s", (usuario.id, " 	"), errors.CheckViolation),
        (com_cancelamento + ", cancelada_por = %s, motivo_cancelamento = 'Motivo'", (2**63 - 1,),
         errors.ForeignKeyViolation),
        ("cancelada_por = %s, motivo_cancelamento = 'Motivo'", (usuario.id,), errors.CheckViolation),
    ):
        with conectar(aplicacao=True) as app:
            try:
                with app.transaction(force_rollback=True):
                    compra_id = app.execute("""
                        INSERT INTO rauvotech.compras (fornecedor_id, usuario_id) VALUES (%s, %s) RETURNING id
                        """, (fornecedor, usuario.id)).fetchone()[0]
                    app.execute(f"UPDATE rauvotech.compras SET {alteracao} WHERE id = %s", (*params, compra_id))
            except erro:
                continue
            raise RuntimeError("O esquema aceitou auditoria de cancelamento inválida.")


def verificar_filtros(usuario, compra_id, inicial):
    data = inicial["criada_em"].astimezone(compras.FUSO).date()
    compras_encontradas = compras.listar(usuario, "NF-LOCAL", situacao="pedido", inicio=data, fim=data)
    cluster.exigir([c["id"] for c in compras_encontradas] == [compra_id], "Pesquisa com filtros falhou.")
    cluster.exigir(not compras.listar(usuario, "NF-LOCAL", situacao="cancelada"), "Filtro de situação falhou.")


def testar_instalacao_legada(conectar):
    with conectar() as admin:
        executar_sql(admin, "schema.sql")
        # Em banco descartável vazio, reproduz o DDL anterior de compras sem copiar o esquema inteiro.
        admin.execute("ALTER TABLE rauvotech.compras DROP COLUMN cancelada_por, DROP COLUMN motivo_cancelamento")
        admin.execute("GRANT USAGE ON SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT USAGE ON DOMAIN rauvotech.valor_monetario TO rauvotech_app")
        admin.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA rauvotech TO rauvotech_app")
        executar_sql(admin, "estoque_permissoes.sql")
        usuario, produto, _ = cluster.preparar_dados(admin)
        fornecedor = admin.execute(
            "INSERT INTO rauvotech.fornecedores (nome) VALUES ('Fornecedor legado') RETURNING id",
        ).fetchone()[0]
        cancelada_legada = admin.execute("""
            INSERT INTO rauvotech.compras (fornecedor_id, usuario_id, situacao, cancelada_em)
            VALUES (%s, %s, 'cancelada', CURRENT_TIMESTAMP) RETURNING id
            """, (fornecedor, usuario.id)).fetchone()[0]

    @contextmanager
    def transacao():
        with conectar(aplicacao=True) as conexao, conexao.transaction():
            yield conexao

    with patch.object(compras, "transaction", transacao):
        item_pedido = compras.validar_item(produto, 2, "3.50", "0.00")
        pedido = compras.registrar(usuario, fornecedor, [item_pedido])
        parcial = compras.registrar(usuario, fornecedor, [item_pedido])
        item_id = compras.consultar(usuario, parcial)["itens"][0]["id"]
        compras.receber(usuario, parcial, 0, {item_id: 1}, "C01", date(2026, 12, 20))
        antes = compras.consultar(usuario, parcial)
        historica = compras.consultar(usuario, cancelada_legada)
        esperar_erro_compra("migração de auditoria", compras.cancelar, usuario, parcial, 1, "Legado",
                            confirmado=True)
        cluster.exigir(compras.consultar(usuario, parcial) == antes,
                       "A falha por ausência da migração deixou estorno ou título cancelado.")

        with conectar() as admin:
            executar_sql(admin, "compras_cancelamento_proposta.sql")
            verificar_restricao_auditoria(admin, False)
            admin.execute("GRANT UPDATE (custo_unitario) ON rauvotech.itens_compra TO rauvotech_app")
            admin.execute("CREATE ROLE compras_privilegio_teste")
            admin.execute("GRANT UPDATE (valor) ON rauvotech.movimentacoes_financeiras TO compras_privilegio_teste")
            admin.execute("GRANT compras_privilegio_teste TO rauvotech_app WITH INHERIT FALSE, SET TRUE")
            try:
                executar_sql(admin, "compras_permissoes.sql")
            except errors.RaiseException as erro:
                admin.execute("ROLLBACK")
                cluster.exigir("compras_privilegio_teste" in str(erro), "A auditoria falhou por outro motivo.")
            else:
                raise RuntimeError("As permissões permitiram escrita proibida herdada.")
            admin.execute("REVOKE compras_privilegio_teste FROM rauvotech_app")
            executar_sql(admin, "compras_permissoes.sql")
            verificar_permissoes(admin)

        with conectar(aplicacao=True) as app:
            verificar_escritas_proibidas(app)
        verificar_regras_auditoria(conectar, usuario, fornecedor)
        for id_, documento in ((cancelada_legada, historica), (parcial, antes)):
            atual = compras.consultar(usuario, id_)
            cluster.exigir(atual.pop("cancelada_por") is None and atual.pop("motivo_cancelamento") is None
                           and atual == documento, "A migração alterou dados anteriores.")
        for id_ in (pedido, parcial):
            documento = compras.consultar(usuario, id_)
            compras.cancelar(usuario, id_, documento["revisao"], "Cancelamento após migração", confirmado=True)
            verificar_cancelamento(compras.consultar(usuario, id_), documento, usuario, "Cancelamento após migração")

    print("Instalação anterior: migração preservou dados, permissões e cancelamentos verificados.")


if __name__ == "__main__":
    cluster.main(testar, __doc__)

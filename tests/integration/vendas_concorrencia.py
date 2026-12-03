"""Teste explícito de Vendas em PostgreSQL local descartável, sem DSN externo."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from queue import Queue
from threading import Event
from unittest.mock import patch

from psycopg import errors
from psycopg.rows import dict_row

from database.estoque import consultar_posicao
from services import compras, estoque, vendas
from tests.integration import compras_concorrencia as integracao_compras
from tests.integration import estoque_concorrencia as cluster


LOCAL = "VENDA-TESTE"
VENCIMENTO = date(2026, 12, 20)
executar_sql = integracao_compras.executar_sql
exigir = cluster.exigir


def esperar_erro(trecho, operar, *args, **kwargs):
    try:
        operar(*args, **kwargs)
    except vendas.VendaErro as erro:
        exigir(trecho in str(erro), f"Falha inesperada: {erro}")
    else:
        raise RuntimeError(f"{operar.__name__} deveria falhar com {trecho!r}.")


def verificar_permissoes(conectar):
    with conectar() as admin, admin.cursor(row_factory=dict_row) as cursor:
        cursor.execute((cluster.RAIZ / "database/vendas_verificar_permissoes.sql").read_text(encoding="utf-8"))
        linhas = cursor.fetchall()
        exigir(len(linhas) == 2, "Esperados os privilégios de vendas e seus itens para rauvotech_app.")
        esperadas = {"vendas": {"situacao", "pedido_em", "faturada_em", "referencia_faturamento",
                               "cancelada_em", "cancelada_por", "motivo_cancelamento"}, "itens_venda": set()}
        for linha in linhas:
            exigir(linha["pode_ler"] and linha["pode_inserir"]
                   and set(linha["colunas_atualizaveis"]) == esperadas[linha["tabela"]]
                   and not any(linha[c] for c in ("e_proprietario", "e_superusuario", "pode_atualizar_tabela",
                                                 "pode_excluir", "pode_truncar")), "Permissão de Vendas incorreta.")
        exigir(cursor.nextset(), "Falta a consulta de pré-requisitos dos bloqueios.")
        bloqueios = cursor.fetchall()
        exigir(len(bloqueios) == 4 and all(linha["pode_bloquear"] for linha in bloqueios),
               "Algum bloqueio de linha perdeu os privilégios necessários.")
        integracao_compras.verificar_permissoes(admin)

    with conectar(aplicacao=True) as app:
        for tabela, colunas in (
            ("itens_venda", ("quantidade", "preco_unitario", "custo_unitario", "desconto")),
            ("vendas", ("cliente_id", "usuario_id")),
        ):
            comandos = [f"UPDATE rauvotech.{tabela} SET {c} = {c} WHERE false" for c in colunas]
            comandos.extend((f"DELETE FROM rauvotech.{tabela} WHERE false", f"TRUNCATE rauvotech.{tabela}"))
            for comando in comandos:
                try:
                    with app.transaction(force_rollback=True):
                        app.execute(comando)
                except errors.InsufficientPrivilege:
                    continue
                raise RuntimeError(f"Escrita proibida aceita: {comando}")


def verificar_auditoria(admin, validada):
    exigir(admin.execute("""
        SELECT convalidated FROM pg_constraint
        WHERE conrelid = 'rauvotech.vendas'::regclass AND conname = 'vendas_cancelamento_auditado'
        """).fetchone() == (validada,), "Validação da restrição de auditoria incorreta.")


class Cenario:
    def __init__(self, conectar):
        self.conectar = conectar
        with conectar() as admin:
            self.usuario, self.produto, _ = cluster.preparar_dados(admin)
            self.cliente = admin.execute(
                "INSERT INTO rauvotech.clientes (nome) VALUES ('Cliente descartável') RETURNING id",
            ).fetchone()[0]

    @contextmanager
    def transacao(self):
        with self.conectar(aplicacao=True) as conexao, conexao.transaction():
            yield conexao

    def detalhe(self, venda):
        return vendas.consultar(self.usuario, venda)

    def orcamento(self, quantidades, cliente=None, preco="10", desconto="0"):
        return vendas.registrar(self.usuario, cliente, [
            vendas.validar_item(self.produto, quantidade, preco, "3", desconto) for quantidade in quantidades
        ])

    def pedido(self, quantidades, **campos):
        venda = self.orcamento(quantidades, **campos)
        vendas.confirmar_pedido(self.usuario, venda)
        return venda

    def conferir(self, venda, local=LOCAL):
        return vendas.conferir_faturamento(self.usuario, venda, {i["id"]: local for i in self.detalhe(venda)["itens"]})

    def faturar(self, venda, conferencia, vencimento=VENCIMENTO):
        return vendas.faturar(self.usuario, venda, conferencia, "NF-VENDA-LOCAL", vencimento)

    def cancelar(self, venda, situacao):
        vendas.cancelar(self.usuario, venda, situacao, "Revisão local", confirmado=True)

    def saldo(self, local=LOCAL):
        with self.conectar(aplicacao=True) as app:
            return consultar_posicao(app, self.produto, local)

    def ajuste(self, quantidade, local=LOCAL):
        estoque.registrar_ajuste(self.usuario, self.produto, local, "entrada", quantidade, "Saldo descartável")


def concorrer(cenario, primeira, segunda, mensagem):
    # As duas conferências veem o mesmo estado, antes do primeiro faturamento.
    conferencias = (cenario.conferir(primeira), cenario.conferir(segunda))
    pids = Queue()
    aguardando_commit = Event()
    liberar_commit = Event()
    atualizar = vendas.repositorio.faturar

    @contextmanager
    def transacao():
        with cenario.transacao() as app:
            pids.put(app.info.backend_pid)
            yield app

    def atualizar_e_aguardar(*args):
        atualizar(*args)
        aguardando_commit.set()
        exigir(liberar_commit.wait(15), "Prazo excedido aguardando a operação concorrente.")

    with (patch.object(vendas, "transaction", transacao),
          patch.object(vendas.repositorio, "faturar", atualizar_e_aguardar),
          ThreadPoolExecutor(max_workers=2) as executor):
        operacao1 = executor.submit(cenario.faturar, primeira, conferencias[0])
        try:
            pid1 = pids.get(timeout=10)
            exigir(aguardando_commit.wait(10), "O primeiro faturamento não chegou ao commit.")
            operacao2 = executor.submit(cenario.faturar, segunda, conferencias[1])
            pid2 = pids.get(timeout=10)
            with cenario.conectar() as observador:
                prazo = time.monotonic() + 10
                while pid1 not in observador.execute("SELECT pg_blocking_pids(%s)", (pid2,)).fetchone()[0]:
                    exigir(time.monotonic() < prazo and not operacao2.done(), "Segundo faturamento não aguardou bloqueio.")
                    time.sleep(0.05)
        finally:
            liberar_commit.set()
        exigir(operacao1.result(timeout=15) > 0, "O primeiro faturamento não gerou valor.")
        esperar_erro(mensagem, operacao2.result, timeout=15)


def verificar_custo(cenario):
    usuario, produto = cenario.usuario, cenario.produto
    exigir(vendas.sugerir_custo(usuario, produto) is None, "Ajuste de estoque foi usado como aquisição.")
    with cenario.conectar() as admin:
        fornecedor = admin.execute(
            "INSERT INTO rauvotech.fornecedores (nome) VALUES ('Fornecedor descartável') RETURNING id",
        ).fetchone()[0]

    def receber(custo, desconto):
        compra = compras.registrar(usuario, fornecedor, [compras.validar_item(produto, 2, custo, desconto)])
        item = compras.consultar(usuario, compra)["itens"][0]["id"]
        compras.receber(usuario, compra, 0, {item: 2}, "CUSTO-TESTE", VENCIMENTO)
        return compra

    with patch.object(compras, "transaction", cenario.transacao):
        receber("9.00", "1.01")
        exigir(vendas.sugerir_custo(usuario, produto) == Decimal("8.50"), "Custo líquido arredondado incorreto.")
        compra_cancelada = receber("25.00", "0")
        # Simula uma aquisição legada cancelada que ainda tem entrada sem estorno.
        with cenario.conectar() as admin:
            admin.execute("""
                UPDATE rauvotech.compras SET situacao = 'cancelada', cancelada_em = clock_timestamp(),
                    cancelada_por = %s, motivo_cancelamento = 'Dados legados de teste' WHERE id = %s
                """, (usuario.id, compra_cancelada))
        exigir(vendas.sugerir_custo(usuario, produto) == Decimal("8.50"), "Compra cancelada entrou na sugestão.")
        compra_estornada = receber("33.00", "0")
        original = compras.consultar(usuario, compra_estornada)["movimentos"][0]["id"]
        with cenario.transacao() as app:
            estoque.estornar_movimento_comercial(app, usuario, original, "Entrada revertida para teste")
        exigir(vendas.sugerir_custo(usuario, produto) == Decimal("8.50"), "Entrada estornada entrou na sugestão.")


def regularizar(cenario, titulo):
    def gravar(natureza, estorno_de=None):
        with cenario.transacao() as app:
            app.execute("SELECT id FROM rauvotech.lancamentos_financeiros WHERE id = %s FOR UPDATE", (titulo["id"],))
            return app.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras
                    (lancamento_id, usuario_id, natureza, valor, meio, estorno_de_id, motivo)
                VALUES (%s, %s, %s, %s, 'teste', %s, %s) RETURNING id
                """, (titulo["id"], cenario.usuario.id, natureza, titulo["valor"], estorno_de,
                      "Regularização" if estorno_de else None)).fetchone()[0]
    return gravar


def verificar_cancelada(cenario, antes, venda):
    depois = cenario.detalhe(venda)
    exigir(depois["situacao"] == "cancelada" and depois["cancelada_em"] >= antes["criada_em"]
           and depois["cancelada_por"] == cenario.usuario.id and depois["motivo_cancelamento"] == "Revisão local"
           and depois["pedido_em"] == antes["pedido_em"] and depois["faturada_em"] == antes["faturada_em"]
           and depois["itens"] == antes["itens"], "Dados históricos ou auditoria de cancelamento incorretos.")
    originais = [m for m in depois["movimentos"] if m["estorno_de_id"] is None]
    estornos = {m["estorno_de_id"]: m for m in depois["movimentos"] if m["estorno_de_id"] is not None}
    exigir(originais == antes["movimentos"] and len(originais) == len(estornos),
           "Movimentos originais ou estornos incorretos.")
    for original in originais:
        estorno = estornos[original["id"]]
        exigir(estorno["tipo"] == "entrada" and estorno["localizacao"] == original["localizacao"]
               and estorno["quantidade"] == original["quantidade"], "Estorno não recompôs o local original.")
    exigir([(t["id"], t["valor"]) for t in depois["titulos"]] == [(t["id"], t["valor"]) for t in antes["titulos"]],
           "Cancelamento alterou o valor ou a identidade dos títulos.")
    for titulo in depois["titulos"]:
        exigir(titulo["cancelado_em"] >= titulo["criado_em"] and titulo["liquidado"] == 0
               and titulo["responsavel_cancelamento"] == cenario.usuario.nome
               and titulo["motivo_cancelamento"] == "Revisão local", "Auditoria do título incorreta.")
    return depois


def testar_nova(conectar):
    with conectar() as admin:
        executar_sql(admin, "schema.sql")
        executar_sql(admin, "permissions.sql")
        verificar_auditoria(admin, True)
    verificar_permissoes(conectar)
    cenario = Cenario(conectar)
    with patch.object(vendas, "transaction", cenario.transacao), patch.object(estoque, "transaction", cenario.transacao):
        verificar_custo(cenario)
        cenario.ajuste(12)
        uma = cenario.pedido([2], cliente=cenario.cliente, desconto="1")
        with conectar() as admin:
            admin.execute("UPDATE rauvotech.clientes SET ativo = false WHERE id = %s", (cenario.cliente,))
        concorrer(cenario, uma, uma, "situação atual")
        faturada = cenario.detalhe(uma)
        exigir(faturada["situacao"] == "faturada" and len(faturada["movimentos"]) == len(faturada["titulos"]) == 1
               and faturada["titulos"][0]["valor"] == Decimal("19") and cenario.saldo()[0] == 10
               and faturada["cliente_ativo"] is False, "Faturamento da mesma venda duplicado ou inconsistente.")
        data = faturada["criada_em"].astimezone(vendas.FUSO).date()
        encontradas = vendas.listar(cenario.usuario, "NF-VENDA-LOCAL", situacao="faturada", inicio=data, fim=data)
        exigir([linha["id"] for linha in encontradas] == [uma], "Pesquisa ou filtros falharam.")

        primeira = cenario.pedido([3, 4])
        segunda = cenario.pedido([7])
        concorrer(cenario, primeira, segunda, "Saldo insuficiente")
        exigir(cenario.saldo()[0] == 3 and cenario.detalhe(segunda)["situacao"] == "pedido"
               and not cenario.detalhe(segunda)["movimentos"] and not cenario.detalhe(segunda)["titulos"],
               "A venda concorrente alterou o saldo ou gerou efeitos parciais.")

        pedido = cenario.pedido([1, 1])
        conferencia = cenario.conferir(pedido)
        saldo = cenario.saldo()
        antes = cenario.detalhe(pedido)
        inserir = vendas.repositorio.inserir_titulo

        def titulo_invalido(app, venda_id, usuario_id, valor, vencimento):
            inserir(app, venda_id, usuario_id, Decimal("0"), vencimento)

        with patch.object(vendas.repositorio, "inserir_titulo", titulo_invalido):
            esperar_erro("Não foi possível", cenario.faturar, pedido, conferencia)
        with patch.object(vendas.repositorio, "faturar", side_effect=errors.CheckViolation("falha após título")):
            esperar_erro("Não foi possível", cenario.faturar, pedido, conferencia)
        exigir(cenario.saldo() == saldo and cenario.detalhe(pedido) == antes,
               "O rollback não preservou estoque, pedido ou financeiro.")
        cenario.faturar(pedido, conferencia)
        exigir(cenario.saldo()[0] == 1, "Retentativa válida não faturou a venda.")

        saldo = cenario.saldo()
        movimentar = regularizar(cenario, faturada["titulos"][0])
        pagamento = movimentar("liquidacao")
        antes = cenario.detalhe(uma)
        esperar_erro("recebimentos financeiros sem estorno", cenario.cancelar, uma, "faturada")
        exigir(cenario.saldo() == saldo and cenario.detalhe(uma) == antes, "Cancelamento bloqueado deixou efeitos.")
        movimentar("estorno", pagamento)
        antes = cenario.detalhe(uma)
        with patch.object(vendas.repositorio, "cancelar", side_effect=errors.CheckViolation("falha após estorno")):
            esperar_erro("Não foi possível", cenario.cancelar, uma, "faturada")
        exigir(cenario.saldo() == saldo and cenario.detalhe(uma) == antes, "Falha no cancelamento deixou efeitos.")
        cenario.cancelar(uma, "faturada")
        cancelada = verificar_cancelada(cenario, antes, uma)
        exigir(cenario.saldo()[0] == saldo[0] + 2, "Cancelamento não repôs o saldo do local.")
        esperar_erro("situação atual", cenario.cancelar, uma, "faturada")
        exigir(cenario.detalhe(uma) == cancelada, "Cancelamento duplicado registrou efeitos.")
        with conectar(aplicacao=True) as app:
            titulo_id = faturada["titulos"][0]["id"]
            exigir(app.execute("""
                SELECT natureza FROM rauvotech.movimentacoes_financeiras WHERE lancamento_id = %s ORDER BY id
                """, (titulo_id,)).fetchall() == [("liquidacao",), ("estorno",)], "Histórico financeiro perdido.")

        zero = cenario.pedido([1], preco="0")
        cenario.faturar(zero, cenario.conferir(zero), vencimento=None)
        detalhe = cenario.detalhe(zero)
        exigir(detalhe["situacao"] == "faturada" and len(detalhe["movimentos"]) == 1 and not detalhe["titulos"],
               "Venda de valor zero teve efeitos financeiros indevidos.")
    print("Instalação nova: custo, permissões, duas concorrências, faturamento, rollback e cancelamento aprovados.")


def testar_legado(conectar):
    with conectar() as admin:
        # Reconstitui a definição anterior antes de criar a tabela para obter os nomes originais
        # das restrições gerados pelo PostgreSQL. O restante do esquema é compartilhado.
        ddl = (cluster.RAIZ / "database/schema.sql").read_text(encoding="utf-8")
        antes, marcador, restante = ddl.partition("CREATE TABLE rauvotech.vendas (")
        tabela, proxima, depois = restante.partition("CREATE TABLE rauvotech.itens_venda (")
        tabela = tabela.split("    CONSTRAINT vendas_faturamento_cronologia", 1)[0].rstrip().removesuffix(",")
        tabela = tabela.replace("    cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,\n", "")
        tabela = tabela.replace("    motivo_cancelamento TEXT,\n", "")
        tabela = tabela.replace("    faturada_em TIMESTAMPTZ,",
                                "    faturada_em TIMESTAMPTZ CHECK (pedido_em IS NOT NULL AND faturada_em >= pedido_em),")
        admin.execute(antes + marcador + tabela + "\n);\n\n" + proxima + depois)
        admin.execute("GRANT USAGE ON SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT USAGE ON DOMAIN rauvotech.valor_monetario TO rauvotech_app")
        admin.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA rauvotech TO rauvotech_app")
        executar_sql(admin, "estoque_permissoes.sql")
        executar_sql(admin, "compras_permissoes.sql")
    cenario = Cenario(conectar)
    with conectar() as admin:
        historica = admin.execute("""
            INSERT INTO rauvotech.vendas (usuario_id, situacao, pedido_em, cancelada_em)
            VALUES (%s, 'cancelada', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) RETURNING id
            """, (cenario.usuario.id,)).fetchone()[0]
    with patch.object(vendas, "transaction", cenario.transacao), patch.object(estoque, "transaction", cenario.transacao):
        antiga = cenario.detalhe(historica)
        esperar_erro("Não foi possível", cenario.orcamento, [1])
        with conectar() as admin:
            pedido = admin.execute("""
                INSERT INTO rauvotech.vendas (usuario_id, situacao, pedido_em)
                VALUES (%s, 'pedido', CURRENT_TIMESTAMP) RETURNING id
                """, (cenario.usuario.id,)).fetchone()[0]
            admin.execute("""
                INSERT INTO rauvotech.itens_venda (venda_id, produto_id, quantidade, preco_unitario, custo_unitario)
                VALUES (%s, %s, 2, 10, 3)
                """, (pedido, cenario.produto))
        antes = cenario.detalhe(pedido)
        esperar_erro("migração de auditoria", cenario.cancelar, pedido, "pedido")
        exigir(cenario.detalhe(pedido) == antes, "Instalação anterior perdeu dados na falha de cancelamento.")
        with conectar() as admin:
            executar_sql(admin, "vendas_cancelamento_proposta.sql")
            verificar_auditoria(admin, False)
            admin.execute("GRANT UPDATE (preco_unitario) ON rauvotech.itens_venda TO rauvotech_app")
            admin.execute("CREATE ROLE vendas_privilegio_teste")
            admin.execute("GRANT UPDATE (custo_unitario) ON rauvotech.itens_venda TO vendas_privilegio_teste")
            admin.execute("GRANT vendas_privilegio_teste TO rauvotech_app WITH INHERIT FALSE, SET TRUE")
            try:
                executar_sql(admin, "vendas_permissoes.sql")
            except errors.RaiseException as erro:
                admin.execute("ROLLBACK")
                exigir("vendas_privilegio_teste" in str(erro), "A recusa de permissões falhou por outro motivo.")
            else:
                raise RuntimeError("O script permitiu acesso residual via SET ROLE.")
            admin.execute("REVOKE vendas_privilegio_teste FROM rauvotech_app")
            executar_sql(admin, "vendas_permissoes.sql")
        verificar_permissoes(conectar)
        depois = cenario.detalhe(historica)
        exigir(depois.pop("cancelada_por") is None and depois.pop("motivo_cancelamento") is None and depois == antiga,
               "A migração alterou a venda cancelada anterior.")
        orcamento = cenario.orcamento([1])
        for id_, situacao in ((orcamento, "orcamento"), (pedido, "pedido")):
            anterior = cenario.detalhe(id_)
            cenario.cancelar(id_, situacao)
            verificar_cancelada(cenario, anterior, id_)
        cenario.ajuste(4, "OUTRO-LOCAL")
        novo = cenario.pedido([2])
        cenario.faturar(novo, cenario.conferir(novo, "OUTRO-LOCAL"))
        anterior = cenario.detalhe(novo)
        cenario.cancelar(novo, "faturada")
        verificar_cancelada(cenario, anterior, novo)
        exigir(cenario.saldo("OUTRO-LOCAL")[0] == 4, "Estorno após migração não repôs o saldo.")
    print("Instalação anterior: migração, privilégios e cancelamentos auditados aprovados.")


def testar(conectar):
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app")
        admin.execute("CREATE DATABASE vendas_legado")
    testar_nova(conectar)

    def conectar_legado(*, aplicacao=False):
        return conectar(aplicacao=aplicacao, banco="vendas_legado")

    testar_legado(conectar_legado)


if __name__ == "__main__":
    cluster.main(testar, __doc__)

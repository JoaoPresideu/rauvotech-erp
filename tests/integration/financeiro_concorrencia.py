"""Financeiro em PostgreSQL local descartável. Execute somente após revisão."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import date
from queue import Queue
from threading import Event, current_thread
from unittest.mock import patch

from psycopg import errors

from services import compras, estoque, financeiro as fin, ordens_servico as os, vendas
from tests.integration import estoque_concorrencia as cluster
from tests.integration.ordens_servico_concorrencia import Cenario, executar_sql, falha


exigir = cluster.exigir
DIA = date(2026, 12, 4)


def concorrer(cenario, primeira, segunda, erro=None, mensagem=""):
    pids = Queue()
    pronta, liberar = Event(), Event()
    titular = None

    @contextmanager
    def transacao():
        with cenario.vendas.transacao() as conexao:
            pids.put(conexao.info.backend_pid)
            yield conexao
            if current_thread() is titular:
                pronta.set()
                exigir(liberar.wait(15), "Prazo excedido para liberar a primeira transação.")

    def iniciar():
        nonlocal titular
        titular = current_thread()
        return primeira()

    with ExitStack() as contexto:
        for modulo in (fin, compras, vendas, os):
            contexto.enter_context(patch.object(modulo, "transaction", transacao))
        executor = contexto.enter_context(ThreadPoolExecutor(max_workers=2))
        inicial = executor.submit(iniciar)
        try:
            pid1 = pids.get(timeout=10)
            exigir(pronta.wait(10), "A primeira operação não chegou ao commit.")
            concorrente = executor.submit(segunda)
            pid2 = pids.get(timeout=10)
            with cenario.conectar() as observador:
                prazo = time.monotonic() + 8
                while pid1 not in observador.execute("SELECT pg_blocking_pids(%s)", (pid2,)).fetchone()[0]:
                    exigir(time.monotonic() < prazo and not concorrente.done(), "A segunda operação não esperou o título.")
                    time.sleep(0.05)
        finally:
            liberar.set()
        inicial.result(timeout=15)
        if erro is None:
            concorrente.result(timeout=15)
        else:
            falha(erro, mensagem, concorrente.result, timeout=15)


def verificar_avulsos(cenario):
    usuario = cenario.usuario
    for tipo in fin.TIPOS:
        titulo = fin.criar(usuario, tipo, "Título descartável", "100", DIA, DIA, confirmado=True)

        def parcial():
            return fin.liquidar(usuario, titulo, "40", "PIX", 0, confirmado=True)

        concorrer(cenario, parcial, parcial, fin.FinanceiroErro, "histórico mudou")
        detalhe = fin.consultar(usuario, titulo)
        exigir(detalhe["liquidado"] == 40 and detalhe["situacao"] == "parcial", "Liquidação parcial incorreta.")
        integral = fin.liquidar(usuario, titulo, "60", "Dinheiro", detalhe["revisao"], confirmado=True)
        exigir(fin.consultar(usuario, titulo)["situacao"] == "liquidado", "Liquidação integral incorreta.")

        def estornar():
            return fin.estornar(usuario, integral, "Correção local", confirmado=True)

        concorrer(cenario, estornar, estornar, fin.FinanceiroErro, "já foi estornada")
        fin.estornar(usuario, detalhe["revisao"], "Correção local", confirmado=True)
        fin.cancelar(usuario, titulo, "Correção local", confirmado=True)
        historico = fin.listar_movimentos(usuario, id=titulo)
        exigir(len(historico) == 4 and sum(m["efeito_caixa"] for m in historico) == 0
               and fin.consultar(usuario, titulo)["situacao"] == "cancelado", "Histórico cancelado incorreto.")


def preparar_documentos_comerciais(cenario, fornecedor, local, *, os_com_peca=False):
    usuario = cenario.usuario
    compra = compras.registrar(usuario, fornecedor, [compras.validar_item(cenario.produto, 1, "10", "0")])
    item = compras.consultar(usuario, compra)["itens"][0]["id"]
    compras.receber(usuario, compra, 0, {item: 1}, local, DIA)
    venda = cenario.vendas.pedido([1], cliente=cenario.cliente)
    cenario.vendas.faturar(venda, cenario.vendas.conferir(venda, local=local), DIA)
    itens_os = [cenario.item(1, servico=True)]
    if os_com_peca:
        itens_os.append(cenario.item(1))
    ordem = cenario.execucao(itens_os)
    os.concluir(usuario, ordem, cenario.conferir(ordem, local=local), DIA)
    return compra, venda, ordem


def verificar_comerciais(cenario, fornecedor):
    usuario = cenario.usuario
    local = cluster.LOCAL
    saldo_inicial, _ = cenario.vendas.saldo(local=local)
    # A compra é cancelada enquanto a venda ainda está faturada.
    exigir(saldo_inicial >= 1, f"A fixture precisa de uma unidade independente da compra em {local}.")
    compra, venda, ordem = preparar_documentos_comerciais(cenario, fornecedor, local)
    # Resolva a revisão de compra fora das threads para que o observador acompanhe a transação de escrita.
    detalhe_compra = compras.consultar(usuario, compra)

    def cancelar_compra():
        return compras.cancelar(usuario, compra, detalhe_compra["revisao"], "Revisão local", confirmado=True)

    documentos = (
        ("compra", detalhe_compra, compras.CompraErro, cancelar_compra),
        ("venda", cenario.vendas.detalhe(venda), vendas.VendaErro,
         lambda: cenario.vendas.cancelar(venda, "faturada")),
        ("ordem_servico", cenario.detalhe(ordem), os.OrdemServicoErro,
         lambda: cenario.cancelar(ordem)),
    )
    for origem, documento, erro, cancelar in documentos:
        titulo = documento["titulos"][0]["id"]
        detalhe = fin.consultar(usuario, titulo)
        exigir(detalhe["origem"] == origem and detalhe["contraparte"], "Resolução de contraparte comercial falhou.")
        filtrados = fin.listar(usuario, id=titulo, origem=origem, contraparte=detalhe["contraparte"], limite=1)
        exigir(len(filtrados) == 1 and filtrados[0]["id"] == titulo, "Filtros SQL de títulos falharam.")
        movimento = fin.liquidar(usuario, titulo, "5", "PIX", 0, confirmado=True)
        falha(erro, "sem estorno", cancelar)

        def estornar():
            return fin.estornar(usuario, movimento, "Estorno local", confirmado=True)

        estornar()
        revisao = fin.consultar(usuario, titulo)["revisao"]

        def liquidar():
            return fin.liquidar(usuario, titulo, "5", "PIX", revisao, confirmado=True)

        if origem == "compra":
            concorrer(cenario, cancelar, liquidar, fin.FinanceiroErro, "foi cancelado")
        else:
            concorrer(cenario, liquidar, cancelar, erro, "sem estorno")
            movimento = fin.consultar(usuario, titulo)["revisao"]
            if origem == "ordem_servico":
                concorrer(cenario, estornar, cancelar)
            else:
                estornar()
                cancelar()
        exigir(fin.consultar(usuario, titulo)["situacao"] == "cancelado", "Título comercial não foi cancelado.")
    exigir(cenario.vendas.saldo(local=local)[0] == saldo_inicial,
           f"Os cancelamentos comerciais deveriam restaurar o saldo inicial em {local}.")


def verificar_cancelamentos_com_historico_inconsistente(cenario, fornecedor):
    usuario = cenario.usuario
    local = cluster.LOCAL
    compra, venda, ordem = preparar_documentos_comerciais(cenario, fornecedor, local, os_com_peca=True)
    revisao_compra = compras.consultar(usuario, compra)["revisao"]
    casos = (
        (lambda: compras.consultar(usuario, compra), compras.CompraErro,
         lambda: compras.cancelar(usuario, compra, revisao_compra, "Revisão", confirmado=True)),
        (lambda: cenario.vendas.detalhe(venda), vendas.VendaErro,
         lambda: cenario.vendas.cancelar(venda, "faturada")),
        (lambda: cenario.detalhe(ordem), os.OrdemServicoErro,
         lambda: cenario.cancelar(ordem)),
    )
    saldo = cenario.vendas.saldo(local=local)
    for consultar, erro, cancelar in casos:
        titulo = consultar()["titulos"][0]
        with cenario.conectar() as admin, admin.transaction():
            original = admin.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras
                    (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em)
                SELECT id, %s, 'liquidacao', valor + 1, 'PIX', criado_em, criado_em
                FROM rauvotech.lancamentos_financeiros WHERE id = %s RETURNING id
                """, (usuario.id, titulo["id"])).fetchone()[0]
            admin.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras
                    (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em, motivo, estorno_de_id)
                SELECT lancamento_id, %s, 'estorno', valor, meio, ocorrida_em, registrada_em, 'Fixture', id
                FROM rauvotech.movimentacoes_financeiras WHERE id = %s
                """, (usuario.id, original))
        antes = consultar()
        historico = fin.listar_movimentos(usuario, id=titulo["id"])
        titulo_antes = antes["titulos"][0]
        exigir(titulo_antes["liquidado"] == 0 and titulo_antes["inconsistente"],
               "A fixture deveria ter líquido zero e acúmulo incompatível.")
        falha(erro, "histórico financeiro inconsistente", cancelar)
        exigir(consultar() == antes and cenario.vendas.saldo(local=local) == saldo
               and fin.listar_movimentos(usuario, id=titulo["id"]) == historico,
               "O cancelamento rejeitado alterou o documento, os títulos, os movimentos ou o saldo.")


def verificar_rollback(cenario):
    usuario = cenario.usuario
    titulo = fin.criar(usuario, "a_receber", "Rollback", "10", DIA, DIA, confirmado=True)
    gravar = fin.repositorio.inserir_movimento

    def falhar(*args):
        gravar(*args)
        raise errors.CheckViolation("Falha simulada antes do commit")

    with patch.object(fin.repositorio, "inserir_movimento", falhar):
        falha(fin.FinanceiroErro, "Não foi possível", fin.liquidar, usuario, titulo, "5", "PIX", 0, confirmado=True)
    exigir(not fin.listar_movimentos(usuario, id=titulo), "Rollback deixou movimento financeiro.")


def verificar_periodos(cenario):
    usuario = cenario.usuario
    janeiro, fevereiro = date(2000, 1, 1), date(2000, 2, 1)
    with cenario.conectar() as admin, admin.transaction():
        titulo = admin.execute("""
            INSERT INTO rauvotech.lancamentos_financeiros
                (usuario_id, tipo, descricao, valor, competencia_em, vencimento_em, criado_em,
                 cancelado_em, cancelado_por, motivo_cancelamento)
            VALUES (%s, 'a_receber', 'Fixture histórica', 30, '2000-01-01 03:00+00', '2000-02-01 03:00+00',
                    '2000-01-01 03:00+00', '2000-02-01 05:00+00', %s, 'Fixture')
            RETURNING id
            """, (usuario.id, usuario.id)).fetchone()[0]
        original = admin.execute("""
            INSERT INTO rauvotech.movimentacoes_financeiras
                (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em)
            VALUES (%s, %s, 'liquidacao', 30, 'PIX', '2000-01-02 02:59+00', '2000-01-02 02:59+00')
            RETURNING id
            """, (titulo, usuario.id)).fetchone()[0]
        admin.execute("""
            INSERT INTO rauvotech.movimentacoes_financeiras
                (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em, motivo, estorno_de_id)
            VALUES (%s, %s, 'estorno', 30, 'PIX', '2000-02-01 03:00+00', '2000-02-01 03:00+00', 'Fixture', %s)
            """, (titulo, usuario.id, original))
    primeiro = fin.resumo(usuario, janeiro, janeiro)
    segundo = fin.resumo(usuario, fevereiro, fevereiro)
    sem_diario = fin.resumo(usuario, janeiro, janeiro, com_diario=False)
    exigir(sem_diario == dict(primeiro, dias=[]), "O resumo sem fluxo diário deve preservar os totais.")
    exigir(primeiro["dias"][0]["dia"] == janeiro and primeiro["caixa"]["saldo_final"] == 30
           and segundo["caixa"]["saldo_inicial"] == 30 and segundo["caixa"]["saldo_periodo"] == -30
           and segundo["caixa"]["saldo_final"] == 0, "Limites locais ou estorno em outro período incorretos.")
    exigir(primeiro["competencia"]["a_receber"]["cancelado"] == 30
           and primeiro["competencia"]["a_receber"]["liquido"] == 0, "Competência cancelada incorreta.")


def verificar_privilegios(conectar):
    arquivo = "financeiro_verificar_permissoes.sql"
    casos = (
        ("PUBLIC", ("GRANT SELECT ON rauvotech.movimentacoes_financeiras TO PUBLIC",)),
        ("PUBLIC", ("GRANT UPDATE (cancelado_em) ON rauvotech.lancamentos_financeiros TO PUBLIC",)),
        ("PUBLIC", ("GRANT USAGE ON SEQUENCE rauvotech.movimentacoes_financeiras_id_seq TO PUBLIC",)),
        ("financeiro_teste_associado", (
            "CREATE ROLE financeiro_teste_associado",
            "GRANT financeiro_teste_associado TO rauvotech_app WITH INHERIT FALSE, SET TRUE",
            "GRANT UPDATE (valor) ON rauvotech.movimentacoes_financeiras TO financeiro_teste_associado",
        )),
        ("Falta leitura", ("REVOKE SELECT ON rauvotech.compras FROM rauvotech_app",)),
    )
    with conectar() as admin:
        def verificar_alteracao(instrucoes):
            with admin.transaction():
                for instrucao in instrucoes:
                    admin.execute(instrucao)
                executar_sql(admin, arquivo)
                raise AssertionError("A alteração temporária deveria ser rejeitada.")

        for mensagem, instrucoes in casos:
            falha(errors.RaiseException, mensagem, verificar_alteracao, instrucoes)
            # A exceção sai da transação e desfaz as concessões antes desta verificação.
            executar_sql(admin, arquivo)
        exigir(admin.execute("SELECT to_regrole('financeiro_teste_associado')").fetchone()[0] is None,
               "O papel criado para diagnóstico deveria ter sido revertido.")

    with conectar(aplicacao=True) as app:
        for instrucao in ("UPDATE rauvotech.movimentacoes_financeiras SET valor = 1",
                          "DELETE FROM rauvotech.movimentacoes_financeiras",
                          "TRUNCATE rauvotech.movimentacoes_financeiras",
                          "UPDATE rauvotech.lancamentos_financeiros SET valor = 1"):
            falha(errors.InsufficientPrivilege, "permission denied", app.execute, instrucao)


def verificar_inconsistencias(cenario):
    usuario = cenario.usuario
    # Somente o administrador prepara histórias que os serviços recusariam gravar.
    # Estas fixtures são instaladas depois de todos os cenários com dados válidos.
    casos = (
        ("Saldo excessivo", 120, None, False),
        ("Acúmulo excessivo corrigido", 120, "PIX", False),
        ("Meio de estorno incompatível", 20, "Dinheiro", False),
        ("Cancelado com liquidação efetiva", 20, None, True),
    )
    referencias = []
    with cenario.conectar() as admin, admin.transaction():
        for descricao, valor, meio_estorno, cancelado in casos:
            titulo = admin.execute("""
                INSERT INTO rauvotech.lancamentos_financeiros
                    (usuario_id, tipo, descricao, valor, competencia_em, vencimento_em, criado_em)
                VALUES (%s, 'a_receber', %s, 100, '2000-03-01 03:00+00', '2000-03-02 03:00+00',
                        '2000-03-01 03:00+00')
                RETURNING id
                """, (usuario.id, descricao)).fetchone()[0]
            original = admin.execute("""
                INSERT INTO rauvotech.movimentacoes_financeiras
                    (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em)
                VALUES (%s, %s, 'liquidacao', %s, 'PIX', '2000-03-01 04:00+00', '2000-03-01 04:00+00')
                RETURNING id
                """, (titulo, usuario.id, valor)).fetchone()[0]
            if meio_estorno is not None:
                admin.execute("""
                    INSERT INTO rauvotech.movimentacoes_financeiras
                        (lancamento_id, usuario_id, natureza, valor, meio, ocorrida_em, registrada_em, motivo, estorno_de_id)
                    VALUES (%s, %s, 'estorno', %s, %s, '2000-03-01 05:00+00', '2000-03-01 05:00+00', 'Fixture', %s)
                    """, (titulo, usuario.id, valor, meio_estorno, original))
            if cancelado:
                admin.execute("""
                    UPDATE rauvotech.lancamentos_financeiros
                    SET cancelado_em = '2000-03-01 06:00+00', cancelado_por = %s, motivo_cancelamento = 'Fixture'
                    WHERE id = %s
                    """, (usuario.id, titulo))
            referencias.append((titulo, original, 0 if meio_estorno else valor, cancelado))

    for titulo, original, liquido, cancelado in referencias:
        detalhe, historico = fin.consultar_detalhe(usuario, titulo)
        exigir(detalhe["situacao"] == "inconsistente" and detalhe["liquidado"] == liquido,
               "A consulta detalhada não sinalizou a inconsistência esperada.")
        if cancelado:
            exigir(detalhe["pendente"] == 0, "Título cancelado precisa manter pendente zero.")
        listados = fin.listar(usuario, id=titulo, situacao="inconsistente", cancelados=True)
        exigir([linha["id"] for linha in listados] == [titulo], "A listagem não sinalizou o título inconsistente.")
        falha(fin.FinanceiroErro, "Histórico financeiro inconsistente", fin.liquidar,
              usuario, titulo, "1", "PIX", detalhe["revisao"], confirmado=True)
        falha(fin.FinanceiroErro, "Histórico financeiro inconsistente", fin.estornar,
              usuario, original, "Fixture", confirmado=True)
        falha(fin.FinanceiroErro, "Histórico financeiro inconsistente", fin.cancelar,
              usuario, titulo, "Fixture", confirmado=True)
        exigir(fin.listar_movimentos(usuario, id=titulo) == historico, "Uma operação alterou o histórico inválido.")
    falha(fin.FinanceiroErro, "títulos com histórico inconsistente", fin.resumo, usuario, DIA, DIA)


def testar(conectar):
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app")
        for arquivo in ("schema.sql", "permissions.sql"):
            executar_sql(admin, arquivo)
        fornecedor = admin.execute("""
            INSERT INTO rauvotech.fornecedores (nome) VALUES ('Fornecedor descartável') RETURNING id
            """).fetchone()[0]
    verificar_privilegios(conectar)
    cenario = Cenario(conectar)
    with ExitStack() as contexto:
        for modulo in (fin, compras, vendas, os, estoque):
            contexto.enter_context(patch.object(modulo, "transaction", cenario.vendas.transacao))
        verificar_avulsos(cenario)
        verificar_comerciais(cenario, fornecedor)
        verificar_rollback(cenario)
        verificar_periodos(cenario)
        verificar_cancelamentos_com_historico_inconsistente(cenario, fornecedor)
        verificar_inconsistencias(cenario)
    print("Financeiro local: permissões, títulos, concorrência, rollback e fluxo de caixa aprovados.")


if __name__ == "__main__":
    cluster.main(testar, __doc__)

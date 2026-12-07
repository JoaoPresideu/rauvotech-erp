"""Exercita Ordens de Serviço em PostgreSQL local descartável."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
from threading import Event
from unittest.mock import patch

from psycopg import errors

from services import estoque, ordens_servico as os, vendas
from tests.integration import estoque_concorrencia as cluster
from tests.integration import vendas_concorrencia as venda

executar_sql = venda.executar_sql
exigir = cluster.exigir


def falha(tipo, trecho, operacao, *args, **kwargs):
    try:
        operacao(*args, **kwargs)
    except tipo as erro:
        exigir(trecho in str(erro), f"Erro inesperado: {erro}")
        return erro
    raise AssertionError("A operação deveria falhar.")


class Cenario:
    def __init__(self, conectar):
        self.vendas = venda.Cenario(conectar)
        self.conectar = conectar
        self.usuario = self.vendas.usuario
        self.cliente = self.vendas.cliente
        self.produto = self.vendas.produto
        with conectar() as admin:
            self.servico = admin.execute("""
                INSERT INTO rauvotech.servicos (nome, preco) VALUES ('Serviço descartável', 20) RETURNING id
                """).fetchone()[0]

    def detalhe(self, id_):
        return os.consultar(self.usuario, id_)

    def abrir(self):
        return os.abrir(self.usuario, self.cliente, "Equipamento descartável", "Teste", numero_serie="LOCAL-OS")

    def diagnosticar(self):
        id_ = self.abrir()
        os.iniciar_diagnostico(self.usuario, id_)
        revisao = self.detalhe(id_)["revisao"]
        os.salvar_diagnostico(self.usuario, id_, revisao, self.usuario.id, "Diagnóstico")
        return id_

    def item(self, quantidade, *, servico=False, preco="10"):
        return os.validar_item(None if servico else self.produto, self.servico if servico else None,
                               quantidade, preco, "0" if servico else "3", "0")

    def orcamento(self, id_, itens):
        os.enviar_orcamento(self.usuario, id_, self.detalhe(id_)["revisao"], itens)

    def execucao(self, itens):
        id_ = self.diagnosticar()
        self.orcamento(id_, itens)
        os.aprovar(self.usuario, id_, confirmado=True)
        return id_

    def conferir(self, id_, local=cluster.LOCAL):
        locais = {i["id"]: local for i in self.detalhe(id_)["itens"] if i["produto_id"] is not None}
        return os.conferir_conclusao(self.usuario, id_, locais)

    def cancelar(self, id_, situacao="concluida", recuperadas=True):
        os.cancelar(self.usuario, id_, situacao, "Cancelamento local", confirmado=True, pecas_recuperadas=recuperadas)


def concorrer(cenario, primeira, segunda, tipo_erro, mensagem):
    pids = Queue()
    aguardando_commit = Event()
    liberar_commit = Event()
    transicionar = os.repositorio.transicionar

    @contextmanager
    def transacao():
        with cenario.vendas.transacao() as app:
            pids.put(app.info.backend_pid)
            yield app

    def transicionar_e_aguardar(*args):
        transicionar(*args)
        aguardando_commit.set()
        exigir(liberar_commit.wait(15), "Prazo excedido aguardando concorrência.")

    with (patch.object(os, "transaction", transacao),
          patch.object(vendas, "transaction", transacao),
          patch.object(os.repositorio, "transicionar", transicionar_e_aguardar),
          ThreadPoolExecutor(max_workers=2) as executor):
        operacao1 = executor.submit(primeira)
        try:
            pid1 = pids.get(timeout=10)
            exigir(aguardando_commit.wait(10), "A primeira OS não chegou ao commit.")
            operacao2 = executor.submit(segunda)
            pid2 = pids.get(timeout=10)
            with cenario.conectar() as observador:
                prazo = time.monotonic() + 10
                while pid1 not in observador.execute("SELECT pg_blocking_pids(%s)", (pid2,)).fetchone()[0]:
                    exigir(time.monotonic() < prazo and not operacao2.done(), "A segunda operação não aguardou bloqueio.")
                    time.sleep(0.05)
        finally:
            liberar_commit.set()
        exigir(operacao1.result(timeout=15) > 0, "A primeira OS deveria ser concluída.")
        falha(tipo_erro, mensagem, operacao2.result, timeout=15)


def verificar_permissoes(conectar, executar_verificacao=True):
    if executar_verificacao:
        with conectar() as admin:
            executar_sql(admin, "ordens_servico_verificar_permissoes.sql")
    with conectar(aplicacao=True) as app:
        for tabela, coluna in (("ordens_servico", "equipamento"),
                              ("itens_ordem_servico", "quantidade"),
                              ("historico_ordens_servico", "situacao_nova")):
            alvo = f"rauvotech.{tabela}"
            for sql in (f"UPDATE {alvo} SET {coluna} = {coluna}", f"DELETE FROM {alvo}", f"TRUNCATE {alvo}"):
                falha(errors.InsufficientPrivilege, tabela, app.execute, sql)


def verificar_permissoes_usuarios(cenario):
    diagnostico = "usuarios_verificar_permissoes.sql"
    with cenario.conectar() as admin:
        executar_sql(admin, diagnostico)
        admin.execute("GRANT INSERT, UPDATE ON rauvotech.usuarios TO rauvotech_app")
        admin.execute("GRANT UPDATE (email) ON rauvotech.usuarios TO rauvotech_app")
        admin.execute("GRANT UPDATE (ativo) ON rauvotech.usuarios TO PUBLIC")
        executar_sql(admin, "usuarios_permissoes_migracao_proposta.sql")
        executar_sql(admin, diagnostico)

        def verificar_concessao(instrucoes):
            with admin.transaction():
                for instrucao in instrucoes:
                    admin.execute(instrucao)
                executar_sql(admin, diagnostico)
                raise AssertionError("A concessão indevida deveria ser rejeitada.")

        falha(errors.RaiseException, "PUBLIC", verificar_concessao, (
            "GRANT SELECT (email) ON rauvotech.usuarios TO PUBLIC",
        ))
        falha(errors.RaiseException, "teste_papel_usuarios", verificar_concessao, (
            "CREATE ROLE teste_papel_usuarios",
            "GRANT teste_papel_usuarios TO rauvotech_app WITH INHERIT FALSE, SET TRUE",
            "GRANT UPDATE (perfil) ON rauvotech.usuarios TO teste_papel_usuarios",
        ))
        executar_sql(admin, diagnostico)

    with cenario.conectar(aplicacao=True) as app:
        usuario_id = cenario.usuario.id
        for campo in ("email", "google_sub", "perfil", "ativo", "nome"):
            falha(errors.InsufficientPrivilege, "usuarios", app.execute,
                  f"UPDATE rauvotech.usuarios SET {campo} = {campo} WHERE id = %s", (usuario_id,))
        falha(errors.InsufficientPrivilege, "usuarios", app.execute,
              "INSERT INTO rauvotech.usuarios (nome, email, perfil) VALUES ('Fixture', 'fixture@example.invalid', 'gestor')")
        falha(errors.InsufficientPrivilege, "usuarios", app.execute,
              "DELETE FROM rauvotech.usuarios WHERE id = %s", (usuario_id,))
        with app.transaction():
            exigir(os.repositorio.tecnico_ativo(app, usuario_id), "O bloqueio do técnico ativo deveria funcionar.")
            exigir(app.execute("SELECT perfil FROM rauvotech.usuarios WHERE id = %s", (usuario_id,)).fetchone()
                   == ("gestor",), "O perfil precisa continuar disponível para a autorização.")


def verificar_fluxo(cenario):
    usuario = cenario.usuario
    id_ = cenario.abrir()
    aberta = cenario.detalhe(id_)
    exigir(aberta["situacao"] == "aberta" and not aberta["itens"] and aberta["diagnostico"] is None
           and aberta["tecnico_id"] is None and len(aberta["historico"]) == 1, "Abertura incorreta.")
    exigir(os.listar(usuario, "local-os", situacao="aberta")[0]["id"] == id_, "Busca por série falhou.")
    os.iniciar_diagnostico(usuario, id_)
    revisao = cenario.detalhe(id_)["revisao"]
    falha(os.OrdemServicoErro, "técnico e o diagnóstico", cenario.orcamento, id_, [cenario.item(1)])
    os.salvar_diagnostico(usuario, id_, revisao, usuario.id, "Diagnóstico")
    falha(os.OrdemServicoErro, "mudou", os.salvar_diagnostico, usuario, id_, revisao, usuario.id, "Antigo")
    cenario.orcamento(id_, [cenario.item(1), cenario.item(2), cenario.item(1, servico=True)])
    falha(os.OrdemServicoErro, "situação atual", cenario.orcamento, id_, [cenario.item(1)])
    falha(os.OrdemServicoErro, "Confirme", os.aprovar, usuario, id_)
    os.aprovar(usuario, id_, confirmado=True)
    falha(os.OrdemServicoErro, "situação atual", os.aprovar, usuario, id_, confirmado=True)
    conferencia = cenario.conferir(id_)
    exigir(len(conferencia.posicoes) == 1 and conferencia.posicoes[0].quantidade == 3, "Agregação incorreta.")
    antes = cenario.detalhe(id_)
    saldo = cenario.vendas.saldo(cluster.LOCAL)
    with patch.object(os.repositorio, "inserir_titulo", side_effect=errors.CheckViolation("Falha financeira")):
        falha(os.OrdemServicoErro, "Não foi possível", os.concluir, usuario, id_, conferencia, venda.VENCIMENTO)
    exigir(cenario.detalhe(id_) == antes and cenario.vendas.saldo(cluster.LOCAL) == saldo, "Rollback financeiro incompleto.")
    transicionar = os.repositorio.transicionar

    def falhar_apos_evento(*args):
        transicionar(*args)
        raise errors.CheckViolation("Falha após evento")

    with patch.object(os.repositorio, "transicionar", side_effect=falhar_apos_evento):
        falha(os.OrdemServicoErro, "Não foi possível", os.concluir, usuario, id_, conferencia, venda.VENCIMENTO)
    exigir(cenario.detalhe(id_) == antes and cenario.vendas.saldo(cluster.LOCAL) == saldo, "Rollback da conclusão incompleto.")
    exigir(os.concluir(usuario, id_, conferencia, venda.VENCIMENTO) == 40, "Total incorreto.")
    concluida = cenario.detalhe(id_)
    titulo, = concluida["titulos"]
    exigir(titulo["tipo"] == "a_receber" and titulo["cliente_id"] is None and titulo["valor"] == 40
           and len(concluida["movimentos"]) == 2, "Efeitos incorretos na conclusão.")
    falha(os.OrdemServicoErro, "recuperação física", cenario.cancelar, id_, recuperadas=False)
    regularizar = venda.regularizar(cenario.vendas, titulo)
    recebimento = regularizar("liquidacao")
    falha(os.OrdemServicoErro, "recebimentos financeiros", cenario.cancelar, id_)
    regularizar("estorno", recebimento)
    cenario.cancelar(id_)
    cancelada = cenario.detalhe(id_)
    exigir(cancelada["concluida_em"] == concluida["concluida_em"] and cancelada["cancelada_por"] == usuario.id
           and cancelada["titulos"][0]["cancelado_em"] is not None and len(cancelada["movimentos"]) == 4
           and cenario.vendas.saldo(cluster.LOCAL)[0] == saldo[0], "Estorno ou auditoria incorretos.")
    exigir([h["situacao_nova"] for h in cancelada["historico"]] ==
           ["aberta", "em_diagnostico", "aguardando_aprovacao", "em_execucao", "concluida", "cancelada"]
           and all(h["usuario_id"] == usuario.id for h in cancelada["historico"]), "Histórico incorreto.")
    falha(os.OrdemServicoErro, "situação atual", cenario.cancelar, id_)

    sem_pecas = cenario.execucao([cenario.item(1, servico=True)])
    os.concluir(usuario, sem_pecas, cenario.conferir(sem_pecas), venda.VENCIMENTO)
    antes = cenario.detalhe(sem_pecas)
    os.entregar(usuario, sem_pecas, confirmado=True)
    entregue = cenario.detalhe(sem_pecas)
    exigir(entregue["entregue_em"] is not None and not entregue["movimentos"]
           and entregue["titulos"] == antes["titulos"], "Entrega gerou efeitos duplicados.")
    falha(os.OrdemServicoErro, "situação atual", os.entregar, usuario, sem_pecas, confirmado=True)
    falha(os.OrdemServicoErro, "situação atual", cenario.cancelar, sem_pecas, "entregue")

    gratuito = cenario.execucao([cenario.item(1, servico=True, preco="0")])
    os.concluir(usuario, gratuito, cenario.conferir(gratuito))
    cenario.cancelar(gratuito, recuperadas=False)
    exigir(not cenario.detalhe(gratuito)["titulos"], "Uma OS de valor zero gerou título.")

    rejeitada = cenario.diagnosticar()
    cenario.orcamento(rejeitada, [cenario.item(1, servico=True)])
    antes = cenario.detalhe(rejeitada)
    cenario.cancelar(rejeitada, "aguardando_aprovacao", recuperadas=False)
    depois = cenario.detalhe(rejeitada)
    exigir(depois["itens"] == antes["itens"] and not depois["movimentos"] and not depois["titulos"],
           "Cancelamento do orçamento perdeu itens ou gerou efeitos.")


def verificar_concorrencia(cenario):
    usuario = cenario.usuario
    local = "OS-CONCORRENCIA"
    cenario.vendas.ajuste(5, local)
    unica = cenario.execucao([cenario.item(1)])
    conferir = cenario.conferir(unica, local)

    def concluir_unica():
        return os.concluir(usuario, unica, conferir, venda.VENCIMENTO)

    concorrer(cenario, concluir_unica, concluir_unica, os.OrdemServicoErro, "situação atual")
    exigir(len(cenario.detalhe(unica)["titulos"]) == 1 and len(cenario.detalhe(unica)["movimentos"]) == 1,
           "Conclusão concorrente duplicou efeitos.")

    primeira = cenario.execucao([cenario.item(3)])
    segunda = cenario.execucao([cenario.item(3)])
    a, b = (cenario.conferir(id_, local) for id_ in (primeira, segunda))
    concorrer(cenario, lambda: os.concluir(usuario, primeira, a, venda.VENCIMENTO),
              lambda: os.concluir(usuario, segunda, b, venda.VENCIMENTO),
              os.OrdemServicoErro, "Saldo insuficiente")
    exigir(cenario.vendas.saldo(local)[0] == 1 and cenario.detalhe(segunda)["situacao"] == "em_execucao",
           "Duas OS consumiram o mesmo saldo.")

    terceira = cenario.execucao([cenario.item(1)])
    pedido = cenario.vendas.pedido([1])
    conferencia = cenario.conferir(terceira, local)
    conferencia_venda = cenario.vendas.conferir(pedido, local)
    concorrer(cenario, lambda: os.concluir(usuario, terceira, conferencia, venda.VENCIMENTO),
              lambda: cenario.vendas.faturar(pedido, conferencia_venda),
              vendas.VendaErro, "Saldo insuficiente")
    exigir(cenario.vendas.saldo(local)[0] == 0 and cenario.vendas.detalhe(pedido)["situacao"] == "pedido",
           "OS e Venda consumiram o mesmo saldo.")


def verificar_legado(conectar):
    schema = (cluster.RAIZ / "database/schema.sql").read_text(encoding="utf-8")
    inicio = schema.index("CREATE TABLE rauvotech.ordens_servico")
    fim = schema.index("CREATE TABLE rauvotech.itens_ordem_servico")
    anterior = """CREATE TABLE rauvotech.ordens_servico (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        cliente_id BIGINT NOT NULL REFERENCES rauvotech.clientes ON DELETE RESTRICT,
        usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
        tecnico_id BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
        equipamento TEXT NOT NULL CHECK (btrim(equipamento) <> ''),
        numero_serie TEXT,
        problema TEXT NOT NULL CHECK (btrim(problema) <> ''),
        diagnostico TEXT CHECK (btrim(diagnostico) <> ''),
        situacao TEXT NOT NULL DEFAULT 'aberta'
            CHECK (situacao IN ('aberta', 'em_diagnostico', 'aguardando_aprovacao', 'em_execucao',
                                'concluida', 'entregue', 'cancelada')),
        aberta_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        concluida_em TIMESTAMPTZ CHECK (concluida_em >= aberta_em),
        entregue_em TIMESTAMPTZ CHECK (concluida_em IS NOT NULL AND entregue_em >= concluida_em),
        cancelada_em TIMESTAMPTZ CHECK (cancelada_em >= coalesce(concluida_em, aberta_em)),
        CHECK (situacao NOT IN ('concluida', 'entregue') OR concluida_em IS NOT NULL),
        CHECK (situacao IN ('concluida', 'entregue', 'cancelada') OR concluida_em IS NULL),
        CHECK ((situacao = 'entregue') = (entregue_em IS NOT NULL)),
        CHECK ((situacao = 'cancelada') = (cancelada_em IS NOT NULL))
    );
    """
    with conectar() as admin:
        admin.execute(schema[:inicio] + anterior + schema[fim:])
        admin.execute("GRANT USAGE ON SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA rauvotech TO rauvotech_app")
        admin.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rauvotech TO rauvotech_app")
    cenario = Cenario(conectar)
    with conectar() as admin:
        campos = (cenario.cliente, cenario.usuario.id)
        erro = falha(errors.CheckViolation, "ordens_servico", admin.execute, """
            INSERT INTO rauvotech.ordens_servico (cliente_id, usuario_id, equipamento, problema)
            VALUES (%s, %s, 'Legado', 'Teste')
            """, campos)
        nome = erro.diag.constraint_name
        exigir(nome == "ordens_servico_check1", "O nome da restrição anterior diverge da migração.")
        definicao, = admin.execute("""
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid = 'rauvotech.ordens_servico'::regclass AND conname = %s
            """, (nome,)).fetchone()
        exigir("entregue_em >= concluida_em" in definicao, "A falha não veio da restrição de entrega.")
        print(f"Restrição anterior confirmada no catálogo: {nome}.")
        legado = admin.execute("""
            INSERT INTO rauvotech.ordens_servico
                (cliente_id, usuario_id, equipamento, problema, situacao, concluida_em, cancelada_em)
            VALUES (%s, %s, 'Legado', 'Teste', 'cancelada', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) RETURNING id
            """, campos).fetchone()[0]
        anterior = admin.execute("SELECT * FROM rauvotech.ordens_servico WHERE id = %s", (legado,)).fetchone()
        executar_sql(admin, "ordens_servico_migracao_proposta.sql")
        depois = admin.execute("SELECT * FROM rauvotech.ordens_servico WHERE id = %s", (legado,)).fetchone()
        exigir(depois == (*anterior, 0, None, None), "Migração alterou dados de OS legada.")
        falha(errors.CheckViolation, "ordens_servico_check", admin.execute, """
            INSERT INTO rauvotech.ordens_servico
                (cliente_id, usuario_id, equipamento, problema, situacao, concluida_em)
            VALUES (%s, %s, 'Cronologia', 'Teste', 'concluida', clock_timestamp() - interval '1 day')
            """, campos)
        falha(errors.CheckViolation, "ordens_servico_entrega_cronologia_ck", admin.execute, """
            INSERT INTO rauvotech.ordens_servico
                (cliente_id, usuario_id, equipamento, problema, situacao, concluida_em, entregue_em)
            VALUES (%s, %s, 'Cronologia', 'Teste', 'entregue', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP - interval '1 day')
            """, campos)
        falha(errors.CheckViolation, "ordens_servico_cancelamento_auditoria_ck", admin.execute, """
            INSERT INTO rauvotech.ordens_servico
                (cliente_id, usuario_id, equipamento, problema, situacao, cancelada_em)
            VALUES (%s, %s, 'Auditoria', 'Teste', 'cancelada', CURRENT_TIMESTAMP)
            """, campos)
        executar_sql(admin, "permissions.sql")
        admin.execute("GRANT UPDATE (equipamento) ON rauvotech.ordens_servico TO rauvotech_app")
        admin.execute("GRANT UPDATE ON rauvotech.itens_ordem_servico TO rauvotech_app")
        executar_sql(admin, "ordens_servico_permissoes.sql")
        admin.execute("GRANT UPDATE (situacao_nova) ON rauvotech.historico_ordens_servico TO PUBLIC")
        falha(errors.RaiseException, "rauvotech_app", executar_sql, admin, "ordens_servico_verificar_permissoes.sql")
        admin.execute("REVOKE UPDATE (situacao_nova) ON rauvotech.historico_ordens_servico FROM PUBLIC")
        admin.execute("CREATE ROLE os_teste_privilegio NOINHERIT")
        admin.execute("GRANT DELETE ON rauvotech.itens_ordem_servico TO os_teste_privilegio")
        admin.execute("GRANT os_teste_privilegio TO rauvotech_app WITH INHERIT FALSE, SET TRUE")
        falha(errors.RaiseException, "os_teste_privilegio", executar_sql, admin, "ordens_servico_permissoes.sql")
        admin.execute("ROLLBACK")
        admin.execute("REVOKE os_teste_privilegio FROM rauvotech_app")
    verificar_permissoes(conectar)
    with patch.object(os, "transaction", cenario.vendas.transacao):
        exigir(not cenario.detalhe(legado)["historico"], "A migração inventou eventos históricos.")
        exigir(cenario.detalhe(cenario.abrir())["situacao"] == "aberta", "A migração não corrigiu a abertura.")
    print("Migração, preservação de legado e permissões efetivas aprovadas.")


def testar(conectar):
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app")
        admin.execute("CREATE DATABASE os_legado")
        executar_sql(admin, "schema.sql")
        executar_sql(admin, "permissions.sql")
    verificar_permissoes(conectar)
    cenario = Cenario(conectar)
    verificar_permissoes_usuarios(cenario)
    with (patch.object(os, "transaction", cenario.vendas.transacao),
          patch.object(vendas, "transaction", cenario.vendas.transacao),
          patch.object(estoque, "transaction", cenario.vendas.transacao)):
        verificar_fluxo(cenario)
        verificar_concorrencia(cenario)
    print("Instalação nova, fluxos, rollback e concorrência OS/OS e OS/Venda aprovados.")

    def conectar_legado(*, aplicacao=False):
        return conectar(aplicacao=aplicacao, banco="os_legado")

    verificar_legado(conectar_legado)


if __name__ == "__main__":
    cluster.main(testar, __doc__)

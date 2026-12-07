"""Medições comparáveis de interface via AppTest e PostgreSQL descartável."""

from contextlib import contextmanager
from functools import partial
import os
from unittest.mock import patch

from psycopg import Error, sql
from streamlit.testing.v1 import AppTest

from database import cadastros, estoque as estoque_db, usuarios
from database.connection import DatabaseConnectionError, _criar_pool, _transacao_direta, _transacao_pool
from database.diagnostico import medir_execucao
from services import estoque, financeiro, vendas
from tests.integration import estoque_concorrencia as cluster


REPETICOES_AQUECIDAS = 3


def abrir_modulo(modulo):
    return AppTest.from_string(f"""
from database.diagnostico import medir_execucao
from modules.{modulo} import mostrar_{modulo}
from services.autorizacao import autorizar_usuario

with medir_execucao():
    usuario = autorizar_usuario(dict(is_logged_in=True, iss="https://accounts.google.com",
                                     email_verified=True, email="estoque@example.invalid", sub="fixture"))
    mostrar_{modulo}(usuario)
""", default_timeout=30)


def interagir(app, rotulo, executar):
    print(f"Interação: {rotulo}", flush=True)
    executar()
    cluster.exigir(not app.exception and not app.error, f"Falha na interação {rotulo}.")


def medir_financeiro(usuario):
    dia = financeiro.hoje()
    print("Operação de preparação: criação do título", flush=True)
    with medir_execucao():
        titulo = financeiro.criar(usuario, "a_receber", "Fixture de desempenho", "100", dia, dia, confirmado=True)
    app = abrir_modulo("financeiro")
    interagir(app, "resumo inicial", app.run)
    interagir(app, "lista de contas", lambda: app.radio[0].set_value("Contas a receber").run())
    interagir(app, "detalhe do título", lambda: app.selectbox(key="fin_a_receber_titulo").select(titulo).run())

    next(c for c in app.text_input if c.label == "Valor em reais").set_value("10")
    next(c for c in app.selectbox if c.label == "Meio").select("PIX")
    next(c for c in app.checkbox if c.label == "Confirmo a liquidação").check()
    botao = next(b for b in app.button if b.label == "Registrar recebimento")
    interagir(app, "registro de recebimento", lambda: botao.click().run())
    cluster.exigir(len(financeiro.listar_movimentos(usuario, id=titulo)) == 1,
                   "A interação deveria registrar um único recebimento.")


def medir_estoque_e_venda(conectar, banco, usuario, produto):
    # A carga adicional vem depois do roteiro original do Financeiro.
    with conectar(banco=banco) as admin, admin.transaction():
        produtos = admin.execute("""
            INSERT INTO rauvotech.produtos (categoria_id, sku, nome, preco_venda)
            SELECT p.categoria_id, 'MED-' || n, 'Produto de medição ' || n, 10
            FROM rauvotech.produtos p CROSS JOIN generate_series(1, 26) n
            WHERE p.id = %s RETURNING id
            """, (produto,)).fetchall()
    segundo = produtos[0][0]
    estoque.registrar_ajuste(usuario, produto, "MED-02", "entrada", 5, "Fixture de medição")
    estoque.registrar_ajuste(usuario, segundo, cluster.LOCAL, "entrada", 5, "Fixture de medição")
    venda = vendas.registrar(usuario, None, [
        vendas.validar_item(id_, 1, "10", "3", "0") for id_ in (produto, segundo, produto)
    ])
    vendas.confirmar_pedido(usuario, venda)

    app = abrir_modulo("estoque")
    interagir(app, "página inicial de estoque", app.run)
    chave = f"estoque:{usuario.id}:Saldos"
    interagir(app, "próxima página de estoque", lambda: app.button(key=f"{chave}:proxima").click().run())
    interagir(app, "página anterior de estoque", lambda: app.button(key=f"{chave}:anterior").click().run())

    app = abrir_modulo("vendas")
    interagir(app, "lista de vendas", app.run)
    interagir(app, "detalhe e localizações de dois produtos",
              lambda: app.selectbox(key=f"vendas:{usuario.id}:venda").select(venda).run())


def medir(conectar):
    usar_pool = os.environ.get("RAUVOTECH_POOL") == "1"
    print(f"Modo: {'pool' if usar_pool else 'direto'}", flush=True)
    with conectar() as admin:
        admin.execute("CREATE ROLE rauvotech_app LOGIN")
        for nome in ("schema.sql", "permissions.sql"):
            arquivo = cluster.RAIZ / "database" / nome
            admin.execute(arquivo.read_text(encoding="utf-8"))
        usuario, produto, _ = cluster.preparar_dados(admin)

    for indice in range(REPETICOES_AQUECIDAS + 1):
        banco = f"medicao_{indice}"
        # Cada execução parte da mesma carga e tem seu próprio histórico de recebimentos.
        with conectar(banco="template1") as admin:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE postgres").format(sql.Identifier(banco)))
        rotulo = "fria" if indice == 0 else f"aquecida {indice}"
        print(f"Amostra {rotulo}", flush=True)
        abrir = partial(conectar, login_app=True, banco=banco, options="-c statement_timeout=20s -c timezone=UTC")
        if usar_pool:
            with _criar_pool(abrir) as pool:
                medir_amostra(conectar, banco, usuario, produto, partial(_transacao_pool, pool), indice > 0)
        else:
            medir_amostra(conectar, banco, usuario, produto, partial(_transacao_direta, abrir), indice > 0)


def medir_amostra(conectar, banco, usuario, produto, transacao_local, aquecer):
    @contextmanager
    def transacao_autorizacao():
        try:
            with transacao_local() as conexao:
                yield conexao
        except (DatabaseConnectionError, Error) as erro:
            print(f"Falha local na consulta de acesso ({type(erro).__name__}, "
                  f"SQLSTATE {getattr(erro, 'sqlstate', None) or 'indisponível'})", flush=True)
            raise

    if aquecer:
        with transacao_local() as conexao:
            conexao.execute("SELECT 1")
    with (patch.object(usuarios, "transaction", transacao_autorizacao),
          patch.object(cadastros, "transaction", transacao_local),
          patch.object(estoque_db, "transaction", transacao_local),
          patch.object(estoque, "transaction", transacao_local),
          patch.object(vendas, "transaction", transacao_local),
          patch.object(financeiro, "transaction", transacao_local),
          patch.dict("os.environ", {"RAUVOTECH_DIAGNOSTICO": "1"})):
        medir_financeiro(usuario)
        medir_estoque_e_venda(conectar, banco, usuario, produto)


if __name__ == "__main__":
    cluster.main(medir, __doc__)

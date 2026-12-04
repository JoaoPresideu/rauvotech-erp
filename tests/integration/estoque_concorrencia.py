"""Teste explícito em um cluster PostgreSQL descartável, sem DSN externo."""

import argparse
import os
import shutil
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

import psycopg
from psycopg.errors import InsufficientPrivilege

from database.connection import ativar_modo_teste
from database import estoque as repositorio
from services import estoque
from services.autorizacao import UsuarioAutorizado


RAIZ = Path(__file__).resolve().parents[2]
LOCAL = "TESTE-CONCORRENCIA"


def exigir(condicao, mensagem):
    if not condicao:
        raise RuntimeError(mensagem)


def porta_livre():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def verificar_permissoes(conexao):
    for comando in (
        "UPDATE rauvotech.movimentacoes_estoque SET motivo = 'teste' WHERE false",
        "DELETE FROM rauvotech.movimentacoes_estoque WHERE false",
        "TRUNCATE rauvotech.movimentacoes_estoque",
    ):
        try:
            with conexao.transaction(force_rollback=True):
                conexao.execute(comando)
        except InsufficientPrivilege:
            continue
        raise RuntimeError(f"O papel da aplicação permitiu {comando.split()[0]} no histórico.")
    exigir(conexao.execute("SELECT count(*) FROM rauvotech.movimentacoes_estoque").fetchone() == (0,),
           "A tabela de teste deve estar vazia e permitir leitura.")


def preparar_dados(conexao):
    with conexao.transaction():
        usuario_id = conexao.execute(
            "INSERT INTO rauvotech.usuarios (nome, email, perfil) VALUES (%s, %s, 'gestor') RETURNING id",
            ("Gestor de teste", "estoque@example.invalid"),
        ).fetchone()[0]
        categoria = conexao.execute("INSERT INTO rauvotech.categorias (nome) VALUES (%s) RETURNING id",
                                    ("Categoria de teste",)).fetchone()[0]
        produto = conexao.execute(
            "INSERT INTO rauvotech.produtos (categoria_id, sku, nome, preco_venda) VALUES (%s, %s, %s, %s) RETURNING id",
            (categoria, "TESTE-CONCORRENCIA", "Produto isolado de teste", 1),
        ).fetchone()[0]
        vendas = [conexao.execute(
            """
            INSERT INTO rauvotech.vendas (usuario_id, situacao, pedido_em, faturada_em)
            VALUES (%s, 'faturada', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) RETURNING id
            """, (usuario_id,),
        ).fetchone()[0] for _ in range(2)]
        itens = [conexao.execute(
            """
            INSERT INTO rauvotech.itens_venda (venda_id, produto_id, quantidade, preco_unitario, custo_unitario)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """, (venda, produto, 7, 1, 1),
        ).fetchone()[0] for venda in vendas]
        conexao.execute("SET LOCAL ROLE rauvotech_app")
        repositorio.inserir(conexao, produto, usuario_id, LOCAL, "ajuste_entrada", 10, motivo="Saldo inicial de teste")
    return UsuarioAutorizado(usuario_id, "Gestor de teste", "gestor"), produto, itens


def testar(conectar):
    with conectar() as admin:
        admin.execute((RAIZ / "database/schema.sql").read_text(encoding="utf-8"))
        admin.execute("CREATE ROLE rauvotech_app")
        admin.execute((RAIZ / "database/permissions.sql").read_text(encoding="utf-8"))
        with conectar(aplicacao=True) as app:
            verificar_permissoes(app)
        # Reproduz a concessão anterior e testa a correção avulsa na instância descartável.
        admin.execute("GRANT UPDATE ON rauvotech.movimentacoes_estoque TO rauvotech_app")
        admin.execute((RAIZ / "database/estoque_permissoes.sql").read_text(encoding="utf-8"))
        with conectar(aplicacao=True) as app:
            verificar_permissoes(app)
        usuario, produto, (item_1, item_2) = preparar_dados(admin)

    pids = Queue()

    def segunda_saida():
        with conectar(aplicacao=True) as conexao, conexao.transaction():
            pids.put(conexao.info.backend_pid)
            return estoque.registrar_movimento_comercial(conexao, usuario, "venda", item_2, produto, LOCAL, 7)

    with ThreadPoolExecutor(max_workers=1) as executor, conectar(aplicacao=True) as primeira:
        with primeira.transaction():
            primeira_mov = estoque.registrar_movimento_comercial(primeira, usuario, "venda", item_1, produto, LOCAL, 7)
            segunda = executor.submit(segunda_saida)
            pid = pids.get(timeout=10)
            prazo = time.monotonic() + 10
            while primeira.info.backend_pid not in primeira.execute("SELECT pg_blocking_pids(%s)", (pid,)).fetchone()[0]:
                exigir(time.monotonic() < prazo and not segunda.done(), "A segunda sessão não aguardou o bloqueio esperado.")
                time.sleep(0.05)
        try:
            segunda.result(timeout=15)
        except estoque.EstoqueErro as erro:
            exigir("saldo negativo" in str(erro), f"A segunda saída falhou por um motivo inesperado: {erro}")
        else:
            raise RuntimeError("A segunda saída foi gravada indevidamente.")

        exigir(repositorio.consultar_posicao(primeira, produto, LOCAL) == (3, 2), "Esperados saldo 3 e dois movimentos.")
        saidas = primeira.execute(
            "SELECT id, item_venda_id FROM rauvotech.movimentacoes_estoque WHERE produto_id = %s AND tipo = 'saida'",
            (produto,),
        ).fetchall()
        exigir(saidas == [(primeira_mov, item_1)], "Apenas a primeira saída deveria constar no histórico.")
    print("Aprovado: privilégios verificados, segunda saída bloqueada e rejeitada, saldo final 3.")


def main(executar_cenario=testar, descricao=__doc__):
    ativar_modo_teste()
    parser = argparse.ArgumentParser(description=descricao)
    parser.add_argument("--pg-bin", required=True, type=Path, help="Pasta bin de uma instalação local de PostgreSQL 17 ou superior.")
    args = parser.parse_args()
    exigir(not any(chave.upper().startswith("PG") for chave in os.environ),
           "Execute em um shell sem configurações PG* de conexão. O teste usa apenas um cluster próprio.")
    initdb = (args.pg_bin / "initdb.exe").resolve(strict=True)
    pg_ctl = (args.pg_bin / "pg_ctl.exe").resolve(strict=True)
    pasta = Path(tempfile.mkdtemp(prefix="rauvotech-estoque-")).resolve()
    pasta_temporaria = Path(tempfile.gettempdir()).resolve()
    exigir(pasta.parent == pasta_temporaria, "A pasta de teste deve estar no diretório temporário do sistema.")
    dados = pasta / "dados"
    passfile = pasta / "vazio"

    def conectar(*, aplicacao=False, banco="postgres"):
        conexao = psycopg.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=porta, dbname=banco,
                                  user="postgres", passfile=str(passfile), sslmode="disable", gssencmode="disable",
                                  connect_timeout=5, autocommit=True)
        try:
            exigir(Path(conexao.execute("SHOW data_directory").fetchone()[0]).resolve() == dados.resolve(),
                   "A conexão não pertence ao cluster descartável.")
            exigir(conexao.info.server_version >= 170000, "Use PostgreSQL 17 ou superior.")
            conexao.execute("SET statement_timeout = '20s'")
            conexao.execute("SET TIME ZONE 'UTC'")
            if aplicacao:
                conexao.execute("SET ROLE rauvotech_app")
            return conexao
        except BaseException:
            conexao.close()
            raise

    try:
        porta = porta_livre()
        passfile.touch()
        subprocess.run([initdb, "-D", dados, "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--no-locale"], check=True)
        subprocess.run([pg_ctl, "-D", dados, "-l", pasta / "postgres.log", "-o", f"-h 127.0.0.1 -p {porta}",
                        "-w", "-t", "20", "start"], check=True)
        executar_cenario(conectar)
    finally:
        if (dados / "postmaster.pid").exists():
            subprocess.run([pg_ctl, "-D", dados, "-w", "-t", "20", "-m", "fast", "stop"], check=True)
        exigir(pasta.resolve() == pasta and pasta.parent == pasta_temporaria
               and pasta.name.startswith("rauvotech-estoque-"), "Validação do diretório de limpeza falhou.")
        shutil.rmtree(pasta)


if __name__ == "__main__":
    main()

from html import escape

import streamlit as st

from database.diagnostico import medir_execucao
from database.usuarios import ConsultaUsuarioErro
from modules.cadastros import mostrar_cadastros
from modules.compras import mostrar_compras
from modules.estoque import mostrar_estoque
from modules.financeiro import mostrar_financeiro
from modules.ordens_servico import mostrar_ordens_servico
from modules.vendas import mostrar_vendas
from services.autorizacao import UsuarioAutorizado, autorizar_usuario


LOGO_LATERAL = """<svg xmlns="http://www.w3.org/2000/svg" width="180" height="32" viewBox="0 0 180 32">
  <title>RauvoTech ERP</title>
  <rect width="32" height="32" rx="7" fill="#047857"/>
  <path d="m8 11 5 5-5 5m8 0h8" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round"/>
  <text x="42" y="22" fill="#F3F4F6" font-family="system-ui, sans-serif" font-size="17"
        font-weight="700">RauvoTech ERP</text>
</svg>"""

ESTILOS_APRESENTACAO = """<style>
  .rauvo-banner {
    background: #111827;
    border: 1px solid #374151;
    border-inline-start: .3rem solid #10b981;
    border-radius: .75rem;
    padding: clamp(1rem, 3vw, 1.75rem);
  }
  .rauvo-banner h1 {
    color: #fff;
    font-size: clamp(1.5rem, 4vw, 2.2rem);
    line-height: 1.15;
    margin: 0 0 .4rem;
    padding: 0;
  }
  .rauvo-banner p { color: #e5e7eb; margin: 0; }
  [class*="st-key-rauvo-atalho-"] { min-block-size: 7.5rem; }
  [class*="st-key-rauvo-atalho-"] a { color: #047857; font-weight: 650; }
  .rauvo-atalho-descricao { color: #4b5563; font-size: .875rem; margin: 0; }
  .rauvo-login { text-align: center; }
  .rauvo-marca-terminal {
    display: inline-grid;
    place-items: center;
    inline-size: 3rem;
    block-size: 3rem;
    margin-block-end: .85rem;
    border: 1px solid #047857;
    border-radius: .65rem;
    background: #064e3b;
    color: #d1fae5;
    font: 700 1.25rem monospace;
  }
</style>"""


st.set_page_config(
    page_title="RauvoTech ERP",
    page_icon=":material/computer:",
    layout="wide",
    initial_sidebar_state="auto",
)


def mostrar_inicio():
    st.html(ESTILOS_APRESENTACAO)
    st.html("""
        <section class="rauvo-banner">
          <h1>Boas-vindas ao RauvoTech ERP</h1>
          <p>Sistema de gestão para lojas de informática e assistência técnica.</p>
        </section>
    """)

    st.header("Módulos do sistema")
    for posicao in range(0, len(modulos), 3):
        linha = modulos[posicao:posicao + 3]
        for indice, (coluna, (pagina_modulo, descricao)) in enumerate(zip(st.columns(3), linha), posicao):
            with coluna, st.container(border=True, gap="xxsmall", key=f"rauvo-atalho-{indice}"):
                st.page_link(pagina_modulo, width="stretch")
                st.html(f'<p class="rauvo-atalho-descricao">{escape(descricao)}</p>')

    st.caption(
        "Projeto acadêmico da disciplina de Sistemas de Informação e Tecnologias da UFAPE."
    )


def mostrar_login():
    st.html(ESTILOS_APRESENTACAO)
    with st.container(horizontal_alignment="center"):
        with st.container(width=460, border=True, gap="small"):
            st.html("""
                <section class="rauvo-banner rauvo-login">
                  <span class="rauvo-marca-terminal" aria-hidden="true">&gt;_</span>
                  <h1>RauvoTech ERP</h1>
                  <p>Gestão de lojas de informática e assistência técnica.</p>
                </section>
            """)
            st.caption("Acesso exclusivo a usuários autorizados.")
            if st.button("Entrar com Google", type="primary", width="stretch"):
                try:
                    st.login()
                except Exception:
                    st.error("Não foi possível iniciar o login com Google. Tente novamente.")


def oferecer_saida():
    if st.button("Sair do sistema", icon=":material/logout:"):
        st.session_state.pop("usuario_atual", None)
        try:
            st.logout()
        except Exception:
            st.error("Não foi possível encerrar a sessão. Tente novamente.")
        st.stop()


def exigir_acesso() -> UsuarioAutorizado:
    st.session_state.pop("usuario_atual", None)
    try:
        identidade = st.user.to_dict()
    except Exception:
        st.error("Não foi possível verificar a sessão. Atualize a página e tente novamente.")
        st.stop()

    if identidade.get("is_logged_in") is not True:
        mostrar_login()
        st.stop()

    try:
        usuario = autorizar_usuario(identidade)
    except ConsultaUsuarioErro:
        st.error("Não foi possível verificar seu acesso agora. Tente novamente em instantes.")
        oferecer_saida()
        st.stop()

    if usuario is None:
        st.warning("Acesso não autorizado. Solicite a verificação do seu cadastro à administração.")
        oferecer_saida()
        st.stop()

    return usuario


def mostrar_pagina_cadastros():
    mostrar_cadastros(usuario)


def mostrar_pagina_compras():
    mostrar_compras(usuario)


def mostrar_pagina_vendas():
    mostrar_vendas(usuario)


def mostrar_pagina_estoque():
    mostrar_estoque(usuario)


def mostrar_pagina_ordens_servico():
    mostrar_ordens_servico(usuario)


def mostrar_pagina_financeiro():
    mostrar_financeiro(usuario)


with medir_execucao():
    usuario = exigir_acesso()
    st.session_state["usuario_atual"] = usuario
    st.logo(LOGO_LATERAL, icon_image=":material/terminal:", size="large")

    with st.sidebar, st.container(border=True, gap="xxsmall"):
        st.markdown("**Sua sessão**")
        st.text(usuario.nome)
        st.caption({
            "administrador": "Administrador",
            "gestor": "Gestor",
            "funcionario": "Funcionário",
        }[usuario.perfil])
        oferecer_saida()

    inicio = st.Page(mostrar_inicio, title="Início", icon=":material/home:", default=True)
    modulos = [
        (st.Page(mostrar_pagina_cadastros, title="Cadastros", icon=":material/badge:", url_path="cadastros"),
         "Gestão de registros, produtos e serviços."),
        (st.Page(mostrar_pagina_compras, title="Compras", icon=":material/shopping_cart:", url_path="compras"),
         "Pedidos e recebimentos."),
        (st.Page(mostrar_pagina_vendas, title="Vendas", icon=":material/point_of_sale:", url_path="vendas"),
         "Operações comerciais."),
        (st.Page(mostrar_pagina_estoque, title="Estoque", icon=":material/inventory_2:", url_path="estoque"),
         "Controle de produtos e movimentações."),
        (st.Page(mostrar_pagina_ordens_servico, title="Ordens de serviço",
                 icon=":material/build:", url_path="ordens-de-servico"), "Assistência técnica."),
        (st.Page(mostrar_pagina_financeiro, title="Financeiro",
                 icon=":material/account_balance_wallet:", url_path="financeiro"),
         "Contas e movimentações financeiras."),
    ]
    pagina = st.navigation([inicio, *(pagina for pagina, _ in modulos)])
    pagina.run()

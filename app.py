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


st.set_page_config(
    page_title="RauvoTech ERP",
    page_icon=":material/computer:",
    layout="wide",
    initial_sidebar_state="auto",
)


def mostrar_inicio():
    st.title("RauvoTech ERP")
    st.subheader("Gestão interna de loja e assistência técnica")
    st.write(
        "O RauvoTech ERP reúne em um só lugar os módulos de gestão de uma loja "
        "de informática e assistência técnica. O sistema foi pensado para "
        "apoiar as rotinas de funcionários e gestores."
    )
    st.caption(
        "Projeto acadêmico da disciplina de Sistemas de Informação e Tecnologias da UFAPE."
    )


def mostrar_login():
    with st.container(width=500):
        st.title("RauvoTech ERP")
        st.subheader("Acesso ao sistema")
        with st.container(border=True):
            st.write("Entre com a conta Google cadastrada no RauvoTech ERP.")
            if st.button("Entrar com Google", type="primary", width="stretch"):
                try:
                    st.login()
                except Exception:
                    st.error("Não foi possível iniciar o login com Google. Tente novamente.")
        st.caption("Gestão interna de loja e assistência técnica")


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

    with st.sidebar:
        st.header("RauvoTech ERP")
        st.text(usuario.nome)
        st.caption({
            "administrador": "Administrador",
            "gestor": "Gestor",
            "funcionario": "Funcionário",
        }[usuario.perfil])
        oferecer_saida()

    pagina = st.navigation(
        [
            st.Page(mostrar_inicio, title="Início", icon=":material/home:", default=True),
            st.Page(mostrar_pagina_cadastros, title="Cadastros", icon=":material/badge:", url_path="cadastros"),
            st.Page(mostrar_pagina_compras, title="Compras", icon=":material/shopping_cart:", url_path="compras"),
            st.Page(mostrar_pagina_vendas, title="Vendas", icon=":material/point_of_sale:", url_path="vendas"),
            st.Page(mostrar_pagina_estoque, title="Estoque", icon=":material/inventory_2:", url_path="estoque"),
            st.Page(mostrar_pagina_ordens_servico, title="Ordens de serviço",
                    icon=":material/build:", url_path="ordens-de-servico"),
            st.Page(mostrar_pagina_financeiro, title="Financeiro",
                    icon=":material/account_balance_wallet:", url_path="financeiro"),
        ]
    )
    pagina.run()

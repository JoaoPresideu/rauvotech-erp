import streamlit as st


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


def criar_pagina_modulo(titulo, icone, caminho):
    def mostrar_modulo():
        st.title(titulo)
        st.info("Módulo em desenvolvimento.", icon=":material/info:")

    return st.Page(mostrar_modulo, title=titulo, icon=icone, url_path=caminho)


with st.sidebar:
    st.header("RauvoTech ERP")

pagina = st.navigation(
    [
        st.Page(mostrar_inicio, title="Início", icon=":material/home:", default=True),
        criar_pagina_modulo("Cadastros", ":material/badge:", "cadastros"),
        criar_pagina_modulo("Compras", ":material/shopping_cart:", "compras"),
        criar_pagina_modulo("Vendas", ":material/point_of_sale:", "vendas"),
        criar_pagina_modulo("Estoque", ":material/inventory_2:", "estoque"),
        criar_pagina_modulo(
            "Ordens de serviço", ":material/build:", "ordens-de-servico"
        ),
        criar_pagina_modulo("Financeiro", ":material/account_balance_wallet:", "financeiro"),
    ]
)
pagina.run()

"""Página de consulta e manutenção dos cadastros do ERP."""

import streamlit as st

from modules.apresentacao import moeda, texto
from services import cadastros
from services.autorizacao import UsuarioAutorizado


ENTIDADES = {
    "clientes": "Clientes",
    "fornecedores": "Fornecedores",
    "categorias": "Categorias",
    "produtos": "Produtos",
    "servicos": "Serviços",
}
POR_PAGINA = 25


def _rotulo_categoria(categoria):
    rotulo = _rotulo(categoria)
    return rotulo if categoria["ativo"] else f"{rotulo} (inativa)"


def _campos(entidade, registro, categorias):
    dados = {"nome": st.text_input("Nome (obrigatório)", value=registro.get("nome", ""))}
    if entidade in ("clientes", "fornecedores"):
        documento, email, telefone = st.columns(3)
        dados["documento"] = documento.text_input("CPF ou CNPJ", value=registro.get("documento") or "")
        dados["email"] = email.text_input("E-mail", value=registro.get("email") or "")
        dados["telefone"] = telefone.text_input("Telefone", value=registro.get("telefone") or "")
    elif entidade == "produtos":
        sku, categoria = st.columns(2)
        categoria_atual = registro.get("categoria_id")
        opcoes = [item["id"] for item in categorias.values() if item["ativo"] or item["id"] == categoria_atual]
        dados["sku"] = sku.text_input("SKU (obrigatório)", value=registro.get("sku", ""))
        dados["categoria_id"] = categoria.selectbox(
            "Categoria (obrigatória)",
            opcoes,
            index=opcoes.index(categoria_atual) if categoria_atual in opcoes else None,
            format_func=lambda item: _rotulo_categoria(categorias[item]),
            placeholder="Selecione uma categoria",
        )
        preco, minimo = st.columns(2)
        dados["preco_venda"] = _campo_preco(preco, "Preço de venda", registro.get("preco_venda"))
        dados["estoque_minimo"] = minimo.number_input(
            "Estoque mínimo", min_value=0, max_value=2**31 - 1,
            value=registro.get("estoque_minimo", 0), step=1,
            help="Limite de referência para reposição.",
        )
    elif entidade == "servicos":
        dados["descricao"] = st.text_area("Descrição", value=registro.get("descricao") or "")
        dados["preco"] = _campo_preco(st, "Preço", registro.get("preco"))
    return dados


def _campo_preco(container, rotulo, valor):
    return container.text_input(
        f"{rotulo} em R$ (obrigatório)",
        value="" if valor is None else f"{valor:.2f}".replace(".", ","),
        placeholder="0,00",
        help="Use até duas casas decimais, sem separador de milhar.",
    )


def _salvar(operacao, mensagem, chave, *, limpar_criacao=False):
    try:
        operacao()
    except cadastros.CadastroErro as erro:
        st.error(str(erro))
    else:
        st.session_state[f"{chave}:mensagem"] = mensagem
        if limpar_criacao:
            versao = f"{chave}:criacao"
            st.session_state[versao] = st.session_state.get(versao, 0) + 1
        st.rerun()


def _novo(usuario, entidade, categorias, chave):
    with st.expander("Novo registro"):
        if entidade == "produtos" and not any(item["ativo"] for item in categorias.values()):
            st.info("Cadastre ou reative uma categoria antes de criar um produto.")
            return
        versao = st.session_state.get(f"{chave}:criacao", 0)
        with st.form(f"{chave}:novo:{versao}"):
            dados = _campos(entidade, {}, categorias)
            enviar = st.form_submit_button("Criar registro", type="primary")
        if enviar:
            _salvar(lambda: cadastros.criar(usuario, entidade, dados),
                    "Registro criado.", chave, limpar_criacao=True)


def _editar(usuario, entidade, registro, categorias, chave):
    registro_id = registro["id"]
    versao = registro["atualizado_em"]
    chave_registro = f"{chave}:{registro_id}:{versao.isoformat()}"
    with st.form(f"{chave_registro}:editar"):
        dados = _campos(entidade, registro, categorias)
        enviar = st.form_submit_button("Salvar alterações", type="primary")
    if enviar:
        _salvar(lambda: cadastros.editar(usuario, entidade, registro_id, versao, dados),
                "Alterações salvas.", chave)

    if cadastros.pode(usuario, "alterar_situacao"):
        ativo = not registro["ativo"]
        if st.button("Reativar registro" if ativo else "Inativar registro", key=f"{chave_registro}:situacao"):
            _salvar(lambda: cadastros.alterar_situacao(usuario, entidade, registro_id, versao, ativo),
                    "Registro reativado." if ativo else "Registro inativado.", chave)

    if cadastros.pode(usuario, "excluir"):
        with st.expander("Excluir definitivamente"):
            with st.form(f"{chave_registro}:excluir", clear_on_submit=True, enter_to_submit=False):
                st.warning("A exclusão é permanente. Para preservar um registro, use a inativação.")
                confirmado = st.checkbox(f"Confirmo a exclusão do registro #{registro_id}")
                excluir = st.form_submit_button("Excluir registro")
            if excluir:
                _salvar(lambda: cadastros.excluir(usuario, entidade, registro_id, versao, confirmado=confirmado),
                        "Registro excluído.", chave)


def _rotulo(registro):
    return f"{registro['nome']} · #{registro['id']}"


def _linha(entidade, registro, categorias):
    linha = {"ID": registro["id"], "Nome": registro["nome"]}
    if entidade in ("clientes", "fornecedores"):
        linha.update(Documento=texto(registro["documento"]), Telefone=texto(registro["telefone"]))
        linha["E-mail"] = texto(registro["email"])
    elif entidade == "produtos":
        categoria = categorias.get(registro["categoria_id"])
        linha.update(SKU=registro["sku"], Categoria=_rotulo_categoria(categoria) if categoria else str(registro["categoria_id"]))
        linha["Preço de venda"] = moeda(registro["preco_venda"])
        linha["Estoque mínimo"] = registro["estoque_minimo"]
    elif entidade == "servicos":
        linha["Descrição"] = texto(registro["descricao"])
        linha["Preço"] = moeda(registro["preco"])
    linha["Situação"] = "Ativo" if registro["ativo"] else "Inativo"
    return linha


def mostrar_cadastros(usuario: UsuarioAutorizado):
    st.title("Cadastros")
    if not cadastros.pode(usuario, "consultar"):
        st.error("Seu perfil não tem permissão para consultar cadastros.")
        return
    entidade = st.radio("Tipo de cadastro", ENTIDADES, format_func=ENTIDADES.__getitem__, horizontal=True)
    chave = f"cadastros:{usuario.id}:{entidade}"
    mensagem = st.session_state.pop(f"{chave}:mensagem", None)
    if mensagem:
        st.success(mensagem)

    categorias = {}
    try:
        if entidade == "produtos":
            categorias = {
                item["id"]: item
                for item in cadastros.listar_categorias(usuario)
            }
        if cadastros.pode(usuario, "criar"):
            _novo(usuario, entidade, categorias, chave)

        st.subheader("Filtros")
        busca_col, situacao_col = st.columns([3, 1])
        busca = busca_col.text_input("Pesquisar", key=f"{chave}:busca")
        situacoes = {"Todas": None, "Ativos": True, "Inativos": False}
        situacao = situacao_col.selectbox("Situação", situacoes, key=f"{chave}:filtro")
        chave_pagina = f"{chave}:pagina"
        filtro = (busca, situacao)
        if filtro != st.session_state.get(f"{chave}:filtro_anterior"):
            st.session_state[f"{chave}:filtro_anterior"] = filtro
            st.session_state[chave_pagina] = 0
        pagina = st.session_state[chave_pagina]
        registros = cadastros.listar(usuario, entidade, busca, situacoes[situacao],
                                     limite=POR_PAGINA + 1, deslocamento=pagina * POR_PAGINA)
    except cadastros.CadastroErro as erro:
        st.error(str(erro))
        return

    st.subheader("Resultados")
    if registros:
        st.dataframe([_linha(entidade, registro, categorias) for registro in registros[:POR_PAGINA]],
                     hide_index=True, width="stretch")
    else:
        st.info("Nenhum registro encontrado com os filtros atuais.")

    if pagina or len(registros) > POR_PAGINA:
        anterior, numero, proxima = st.columns([1, 2, 1])
        anterior.button("Anterior", disabled=pagina == 0, key=f"{chave}:anterior",
                        on_click=st.session_state.__setitem__, args=(chave_pagina, pagina - 1))
        numero.caption(f"Página {pagina + 1}")
        proxima.button("Próxima", disabled=len(registros) <= POR_PAGINA, key=f"{chave}:proxima",
                       on_click=st.session_state.__setitem__, args=(chave_pagina, pagina + 1))

    if registros:
        opcoes = {registro["id"]: registro for registro in registros[:POR_PAGINA]}
        selecionado = st.selectbox("Selecionar registro", list(opcoes), index=None,
                                   format_func=lambda item: _rotulo(opcoes[item]),
                                   key=f"{chave}:registro", placeholder="Selecione um registro")
        if selecionado in opcoes:
            registro = opcoes[selecionado]
            st.subheader("Detalhes do registro")
            st.caption(f"Criado em {registro['criado_em']:%d/%m/%Y %H:%M %Z} · "
                       f"Atualizado em {registro['atualizado_em']:%d/%m/%Y %H:%M %Z}")
            if cadastros.pode(usuario, "editar"):
                _editar(usuario, entidade, registro, categorias, chave)

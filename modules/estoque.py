"""Página Streamlit para consulta e movimentação de estoque."""

import streamlit as st

from modules.apresentacao import data, texto
from services import estoque


POR_PAGINA = 25
TIPOS = {
    "entrada": "Entrada comercial",
    "saida": "Saída comercial",
    "ajuste_entrada": "Ajuste de entrada",
    "ajuste_saida": "Ajuste de saída",
}


def _pagina(chave, filtros):
    if chave not in st.session_state or st.session_state.get(f"{chave}:filtros") != filtros:
        st.session_state[f"{chave}:filtros"] = filtros
        st.session_state[chave] = 0
    return st.session_state[chave]


def _navegar(chave, pagina, total):
    if pagina or total > POR_PAGINA:
        anterior, atual, seguinte = st.columns([1, 2, 1])
        anterior.button("Anterior", key=f"{chave}:anterior", disabled=pagina == 0,
                        on_click=st.session_state.__setitem__, args=(chave, pagina - 1))
        atual.caption(f"Página {pagina + 1}")
        seguinte.button("Próxima", key=f"{chave}:proxima", disabled=total <= POR_PAGINA,
                        on_click=st.session_state.__setitem__, args=(chave, pagina + 1))


def _rotulo_produto(produto):
    return f"{produto['sku']} · {produto['nome']} · #{produto['id']}"


def _selecionar_produto(registros, chave, *, opcional=False):
    opcoes = {item["id"]: _rotulo_produto(item) for item in registros[:POR_PAGINA]}
    return st.selectbox("Produto", list(opcoes), format_func=opcoes.__getitem__, index=None,
                        key=chave, placeholder="Todos os produtos" if opcional else "Selecione um produto")


def _saldos(usuario, chave):
    st.subheader("Filtros")
    busca = st.text_input("Pesquisar nome, SKU ou categoria", key=f"{chave}:busca")
    filtro, situacao = st.columns(2)
    criticos = filtro.checkbox("Somente no limite ou abaixo do mínimo")
    ativos = not situacao.checkbox("Incluir produtos inativos")
    pagina = _pagina(chave, (busca, criticos, ativos))
    registros = estoque.listar_saldos(usuario, busca, criticos=criticos, ativos=ativos,
                                      deslocamento=pagina * POR_PAGINA)
    st.subheader("Resultados")
    if registros:
        st.dataframe([
            {"SKU": item["sku"], "Produto": item["nome"], "Categoria": item["categoria"],
             "Saldo": item["saldo"], "Estoque mínimo": item["estoque_minimo"],
             "Nível": "Abaixo do mínimo" if item["saldo"] < item["estoque_minimo"] else
                      "No limite" if item["saldo"] == item["estoque_minimo"] else "Acima do mínimo",
             "Cadastro": "Ativo" if item["ativo"] else "Inativo"}
            for item in registros[:POR_PAGINA]
        ], hide_index=True, width="stretch")
    else:
        st.info("Nenhum produto encontrado com os filtros atuais.")
    _navegar(chave, pagina, len(registros))
    if registros:
        produto_id = _selecionar_produto(registros, f"{chave}:produto")
        if produto_id is not None:
            locais = estoque.listar_locais(usuario, produto_id)
            st.subheader("Saldo por localização")
            if locais:
                st.dataframe([{"Localização": item["localizacao"], "Saldo": item["saldo"]} for item in locais],
                             hide_index=True, width="stretch")
            else:
                st.info("Este produto ainda não tem movimentações.")


def _origem(item):
    for campo, rotulo in (("estorno_de_id", "Estorno da movimentação"), ("item_compra_id", "Item da compra"),
                         ("item_venda_id", "Item da venda"), ("item_ordem_servico_id", "Item da ordem de serviço")):
        if item[campo] is not None:
            return f"{rotulo} #{item[campo]}"
    return "Inventário" if item["quantidade_contada"] is not None else "Ajuste manual"


def _historico(usuario, chave):
    st.subheader("Filtros")
    busca = st.text_input("Pesquisar produto para filtrar o histórico", key=f"{chave}:busca")
    produto_id = None
    if busca.strip():
        produtos = estoque.listar_saldos(usuario, busca)
        if not produtos:
            st.info("Nenhum produto encontrado.")
            return
        produto_id = _selecionar_produto(produtos, f"{chave}:produto")
        if produto_id is None:
            st.caption("Selecione um produto. Refine a pesquisa para ver outros resultados.")
            return
    pagina = _pagina(chave, produto_id)
    registros = estoque.listar_historico(usuario, produto_id, deslocamento=pagina * POR_PAGINA)
    st.subheader("Resultados")
    if registros:
        st.dataframe([
            {"ID": item["id"], "Produto": _rotulo_produto({**item, "id": item["produto_id"]}),
             "Localização": item["localizacao"], "Tipo": TIPOS[item["tipo"]], "Quantidade": item["quantidade"],
             "Contagem física": texto(item["quantidade_contada"]), "Origem": _origem(item),
             "Motivo": texto(item["motivo"]),
             "Responsável": f"{item['responsavel']} · #{item['usuario_id']}",
             "Ocorrência": data(item["ocorrida_em"], horario=True, segundos=True, exibir_fuso=True),
             "Registro": data(item["registrada_em"], horario=True, segundos=True, exibir_fuso=True),
             "Estornada": "Sim" if item["estornada"] else "Não"}
            for item in registros[:POR_PAGINA]
        ], hide_index=True, width="stretch")
    else:
        st.info("Nenhuma movimentação encontrada com os filtros atuais.")
    _navegar(chave, pagina, len(registros))
    if estoque.pode(usuario, movimentar=True):
        _estorno(usuario, chave, registros[:POR_PAGINA])


def _estorno(usuario, chave, registros):
    elegiveis = {item["id"]: f"#{item['id']} · {item['sku']} · {item['localizacao']} · {item['quantidade']} un."
                 for item in registros if item["tipo"].startswith("ajuste_") and not item["estornada"]
                 and item["estorno_de_id"] is None}
    if not elegiveis:
        return
    with st.expander("Estornar ajuste"):
        movimento_id = st.selectbox("Ajuste original", list(elegiveis), format_func=elegiveis.__getitem__,
                                    index=None, key=f"{chave}:estorno", placeholder="Selecione um ajuste")
        if movimento_id is None:
            return
        with st.form(f"{chave}:estorno:{movimento_id}", enter_to_submit=False):
            motivo = st.text_area("Justificativa do estorno")
            confirmar = st.form_submit_button("Registrar estorno")
        if confirmar:
            estorno_id = estoque.estornar_ajuste(usuario, movimento_id, motivo)
            _confirmar(chave, f"Estorno #{estorno_id} registrado.")


def _confirmar(chave, mensagem):
    st.session_state[f"{chave}:mensagem"] = mensagem
    st.rerun()


def _movimentar(usuario, chave, *, inventario):
    busca = st.text_input("Pesquisar nome, SKU ou categoria do produto", key=f"{chave}:busca")
    produtos = estoque.listar_saldos(usuario, busca, ativos=True)
    if not produtos:
        st.info("Nenhum produto ativo encontrado.")
        return
    produto_id = _selecionar_produto(produtos, f"{chave}:produto")
    if len(produtos) > POR_PAGINA:
        st.caption("Refine a pesquisa para selecionar outros produtos.")
    if produto_id is None:
        return
    locais = estoque.listar_locais(usuario, produto_id)
    local_existente = st.selectbox("Localização já registrada", [item["localizacao"] for item in locais],
                                   index=None, key=f"{chave}:{produto_id}:local_existente",
                                   placeholder="Selecione uma localização" if locais else "Nenhuma localização cadastrada")
    codigo = local_existente
    if codigo is None:
        codigo = st.text_input("Código de outra localização", key=f"{chave}:{produto_id}:local",
                               placeholder="Digite o código da localização")
    if not codigo.strip():
        return
    local = estoque.normalizar_localizacao(codigo)
    if inventario:
        _inventario(usuario, chave, produto_id, local)
    else:
        with st.form(f"{chave}:{produto_id}:{local}:ajuste", clear_on_submit=True):
            sentido = st.radio("Tipo de ajuste manual", ("entrada", "saida"), horizontal=True,
                               format_func=lambda valor: "Entrada" if valor == "entrada" else "Saída")
            quantidade = st.number_input("Quantidade movimentada", min_value=1, max_value=estoque.MAX_QUANTIDADE)
            motivo = st.text_area("Justificativa do ajuste")
            enviar = st.form_submit_button("Registrar ajuste", type="primary")
        if enviar:
            movimento = estoque.registrar_ajuste(usuario, produto_id, local, sentido, quantidade, motivo)
            _confirmar(chave, f"Ajuste #{movimento} registrado.")


def _inventario(usuario, chave, produto_id, local):
    chave_contagem = f"{chave}:contagem"
    if st.button("Consultar saldo para contagem"):
        saldo, revisao = estoque.consultar_posicao(usuario, produto_id, local)
        st.session_state[chave_contagem] = (produto_id, local, saldo, revisao)
    contagem = st.session_state.get(chave_contagem)
    if contagem is None or contagem[:2] != (produto_id, local):
        return
    _, _, saldo, revisao = contagem
    st.metric(f"Saldo consultado em {local}", saldo)
    with st.form(f"{chave}:{produto_id}:{local}:{revisao}:inventario", clear_on_submit=True):
        real = st.number_input("Quantidade contada", min_value=0, max_value=estoque.MAX_QUANTIDADE, value=None)
        motivo = st.text_area("Justificativa da conferência")
        enviar = st.form_submit_button("Conferir inventário", type="primary")
    if enviar:
        movimento = estoque.registrar_inventario(usuario, produto_id, local, real, motivo, revisao)
        st.session_state.pop(chave_contagem, None)
        mensagem = f"Ajuste de inventário #{movimento} registrado." if movimento is not None else "Contagem confere com o saldo."
        _confirmar(chave, mensagem)


def mostrar_estoque(usuario):
    st.title("Estoque")
    if not estoque.pode(usuario):
        st.error("Seu perfil não tem permissão para consultar o estoque.")
        return
    secoes = ["Saldos", "Histórico"]
    if estoque.pode(usuario, movimentar=True):
        secoes += ["Ajuste manual", "Inventário"]
    secao = st.radio("Área do estoque", secoes, horizontal=True)
    chave = f"estoque:{usuario.id}:{secao}"
    mensagem = st.session_state.pop(f"{chave}:mensagem", None)
    if mensagem:
        st.success(mensagem)
    try:
        if secao == "Saldos":
            _saldos(usuario, chave)
        elif secao == "Histórico":
            _historico(usuario, chave)
        else:
            _movimentar(usuario, chave, inventario=secao == "Inventário")
    except estoque.EstoqueErro as erro:
        st.error(str(erro))

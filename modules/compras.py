"""Página autenticada de Compras."""

import streamlit as st

from modules.apresentacao import data, linhas_tabela, moeda as _moeda
from services import cadastros, compras, estoque


def _tabela(linhas, campos):
    st.dataframe(linhas_tabela(linhas, campos, fuso=compras.FUSO), hide_index=True, width="stretch")


def _selecionar_cadastro(usuario, entidade, rotulo, chave):
    busca = st.text_input(f"Buscar {rotulo.lower()}", key=f"{chave}:busca")
    linhas = cadastros.listar(usuario, entidade, busca, True, limite=51)
    nomes = {linha["id"]: f"{linha['nome']} ({linha.get('sku') or linha['id']})" for linha in linhas[:50]}
    if len(linhas) > 50:
        st.caption("Mostrando os primeiros 50 resultados. Refine a pesquisa para encontrar outros registros.")
    return st.selectbox(rotulo, list(nomes), format_func=nomes.__getitem__, index=None, key=chave,
                        placeholder=f"Selecione um {rotulo.lower()}" if nomes else "Nenhum registro disponível")


def _nova(usuario, chave):
    fornecedor = _selecionar_cadastro(usuario, "fornecedores", "Fornecedor", f"{chave}:fornecedor")
    produto = _selecionar_cadastro(usuario, "produtos", "Produto", f"{chave}:produto")
    itens = st.session_state.setdefault(f"{chave}:itens", [])
    with st.form(f"{chave}:item"):
        quantidade = st.number_input("Quantidade", min_value=1, max_value=estoque.MAX_QUANTIDADE, step=1)
        custo = st.text_input("Custo unitário")
        desconto = st.text_input("Desconto total do item", value="0,00")
        adicionar = st.form_submit_button("Adicionar item")
    if adicionar:
        itens.append(compras.validar_item(produto, quantidade, custo, desconto))

    if not itens:
        return
    _tabela(
        [dict(vars(item), total=item.total) for item in itens],
        {"produto_id": "Produto (ID)", "quantidade": "Quantidade", "custo_unitario": "Custo unitário",
         "desconto": "Desconto", "total": "Total"},
    )
    if st.button("Remover último item", key=f"{chave}:remover"):
        itens.pop()
        st.rerun()
    st.write(f"Total do pedido {_moeda(sum(item.total for item in itens))}")
    with st.form(f"{chave}:registrar"):
        referencia = st.text_input("Referência do documento")
        registrar = st.form_submit_button("Registrar pedido", type="primary")
    if registrar:
        compra_id = compras.registrar(usuario, fornecedor, itens, referencia)
        itens.clear()
        st.session_state[f"{chave}:mensagem"] = f"Pedido #{compra_id} registrado."
        st.rerun()


def _detalhes(compra):
    st.subheader(f"Compra #{compra['id']}")
    fornecedor = compra["fornecedor"] + (" (inativo)" if compra.get("fornecedor_ativo") is False else "")
    st.write(fornecedor, compras.SITUACOES[compra["situacao"]], _moeda(compra["total"]))
    st.caption(f"Registrada por {compra['responsavel']} em {data(compra['criada_em'], horario=True, fuso=compras.FUSO)}")
    if compra["referencia_documento"]:
        st.write(f"Documento {compra['referencia_documento']}")
    if compra["recebida_em"]:
        st.write(f"Recebimento concluído em {data(compra['recebida_em'], horario=True, fuso=compras.FUSO)}")
    if compra["cancelada_em"]:
        st.write(f"Cancelada em {data(compra['cancelada_em'], horario=True, fuso=compras.FUSO)}")
        if compra.get("responsavel_cancelamento"):
            st.write(f"Responsável {compra['responsavel_cancelamento']}")
            st.write(compra["motivo_cancelamento"])

    campos_itens = {
        "id": "Item", "produto": "Produto", "sku": "SKU", "produto_ativo": "Ativo",
        "quantidade": "Solicitada", "recebida": "Recebida líquida",
    }
    if compra["situacao"] != "cancelada":
        campos_itens["pendente"] = "Pendente"
    campos_itens.update(custo_unitario="Custo unitário", desconto="Desconto", total="Total")
    _tabela(compra["itens"], campos_itens)
    with st.expander("Recebimentos e estornos"):
        if compra["movimentos"]:
            _tabela(compra["movimentos"], {
                "id": "Movimento", "item_compra_id": "Item", "tipo": "Tipo", "produto_id": "Produto (ID)",
                "quantidade": "Quantidade", "localizacao": "Localização", "estorno_de_id": "Estorno do movimento",
                "ocorrida_em": "Ocorrência", "registrada_em": "Registro", "responsavel": "Responsável",
                "motivo": "Justificativa",
            })
        else:
            st.info("Nenhuma movimentação registrada.")
    with st.expander("Contas a pagar"):
        if compra["titulos"]:
            _tabela(compra["titulos"], {
                "id": "Título", "descricao": "Descrição", "valor": "Valor", "liquidado": "Liquidado",
                "competencia_em": "Competência", "vencimento_em": "Vencimento", "responsavel": "Responsável",
                "cancelado_em": "Cancelado em", "responsavel_cancelamento": "Cancelado por",
                "motivo_cancelamento": "Justificativa",
            })
        else:
            st.info("Nenhum título vinculado.")


def _operacoes(usuario, compra, chave):
    snapshot = f"{chave}:conferencia"
    if st.button("Preparar operações", key=f"{snapshot}:carregar"):
        st.session_state[snapshot] = (compra["revisao"], compra["situacao"])
    conferencia = st.session_state.get(snapshot)
    if conferencia is None:
        return
    if conferencia != (compra["revisao"], compra["situacao"]):
        st.warning("A compra mudou. Prepare as operações novamente para atualizar a conferência.")
        return
    compra_id, revisao = compra["id"], compra["revisao"]
    chave = f"{chave}:{revisao}"
    if compra["situacao"] in ("pedido", "recebida_parcialmente"):
        with st.expander("Receber mercadorias", expanded=True):
            itens = [item for item in compra["itens"] if item["pendente"]]
            quantidades = {}
            for item in itens:
                qtd = st.number_input(f"{item['produto']} ({item['sku']}) · item #{item['id']}",
                                      min_value=0, max_value=item["pendente"], step=1,
                                      key=f"{chave}:qtd:{item['id']}")
                if qtd:
                    quantidades[item["id"]] = qtd
            valor = sum(compras.valor_recebimento(item, quantidades.get(item["id"], 0)) for item in itens)
            st.write(f"Valor líquido do recebimento {_moeda(valor)}")
            with st.form(f"{chave}:receber"):
                localizacao = st.text_input("Localização de recebimento")
                vencimento = st.date_input("Vencimento da conta a pagar", value=None, format="DD/MM/YYYY",
                                           disabled=valor == 0)
                receber = st.form_submit_button("Confirmar recebimento")
            if receber:
                compras.receber(usuario, compra_id, revisao, quantidades, localizacao, vencimento)
                return "Recebimento registrado."
    with st.expander("Cancelar compra"):
        with st.form(f"{chave}:cancelar"):
            motivo = st.text_area("Justificativa do cancelamento")
            confirmado = st.checkbox("Confirmo o cancelamento integral desta compra e de seus efeitos.")
            cancelar = st.form_submit_button("Cancelar compra")
        if cancelar:
            compras.cancelar(usuario, compra_id, revisao, motivo, confirmado=confirmado)
            return "Compra cancelada."
    return None


def _consultar(usuario, chave, gravar):
    st.subheader("Filtros")
    busca = st.text_input("Pesquisar por ID, fornecedor ou documento", key=f"{chave}:busca")
    situacao = st.selectbox("Situação", [None, *compras.SITUACOES], key=f"{chave}:situacao",
                            format_func=lambda valor: compras.SITUACOES.get(valor, "Todas"))
    col_inicio, col_fim = st.columns(2)
    inicio = col_inicio.date_input("Criada a partir de", value=None, format="DD/MM/YYYY", key=f"{chave}:inicio")
    fim = col_fim.date_input("Criada até", value=None, format="DD/MM/YYYY", key=f"{chave}:fim")
    filtros = (busca, situacao, inicio, fim)
    if st.session_state.get(f"{chave}:filtros") != filtros:
        st.session_state[f"{chave}:pagina"] = 0
        st.session_state[f"{chave}:filtros"] = filtros
    pagina = st.session_state[f"{chave}:pagina"]
    linhas = compras.listar(usuario, busca, situacao=situacao, inicio=inicio, fim=fim,
                            deslocamento=25 * pagina)
    st.subheader("Resultados")
    anterior, status, proxima = st.columns(3)
    anterior.button("Anterior", disabled=pagina == 0, key=f"{chave}:anterior",
                    on_click=st.session_state.__setitem__, args=(f"{chave}:pagina", pagina - 1))
    status.write(f"Página {pagina + 1}")
    proxima.button("Próxima", disabled=len(linhas) <= 25, key=f"{chave}:proxima",
                   on_click=st.session_state.__setitem__, args=(f"{chave}:pagina", pagina + 1))
    if not linhas:
        st.info("Nenhuma compra encontrada com os filtros atuais.")
        return

    _tabela([dict(linha, situacao=compras.SITUACOES[linha["situacao"]]) for linha in linhas[:25]], {
        "id": "Compra", "fornecedor": "Fornecedor", "referencia_documento": "Documento",
        "situacao": "Situação", "criada_em": "Criação", "total": "Total",
    })
    nomes = {linha["id"]: f"#{linha['id']} · {linha['fornecedor']}" for linha in linhas[:25]}
    selecionada = st.selectbox("Consultar detalhes", list(nomes), format_func=nomes.__getitem__,
                               index=None, key=f"{chave}:compra", placeholder="Selecione uma compra")
    if selecionada is not None:
        compra = compras.consultar(usuario, selecionada)
        _detalhes(compra)
        if gravar and compra["situacao"] != "cancelada":
            mensagem = _operacoes(usuario, compra, f"{chave}:{selecionada}")
            if mensagem:
                st.session_state[f"{chave}:mensagem"] = mensagem
                st.rerun()


def mostrar_compras(usuario):
    st.title("Compras")
    if not compras.pode(usuario):
        st.error("Seu perfil não tem permissão para consultar compras.")
        return
    chave = f"compras:{usuario.id}"
    gravar = compras.pode(usuario, gravar=True)
    secao = st.radio("Área", ["Consultar compras", "Nova compra"], horizontal=True, key=f"{chave}:area") if gravar else "Consultar compras"
    mensagem = st.session_state.pop(f"{chave}:mensagem", None)
    if mensagem:
        st.success(mensagem)
    try:
        if secao == "Nova compra":
            _nova(usuario, chave)
        else:
            _consultar(usuario, chave, gravar)
    except (compras.CompraErro, cadastros.CadastroErro) as erro:
        st.error(str(erro))

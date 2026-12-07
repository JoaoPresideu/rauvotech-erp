"""Página autenticada de Vendas e comprovante comercial imprimível."""

from html import escape

import streamlit as st

from services import cadastros, estoque, vendas


_ITENS_COMERCIAIS = {"produto": "Produto", "sku": "SKU", "quantidade": "Quantidade",
                    "preco_unitario": "Preço unitário", "desconto": "Desconto", "total": "Total líquido"}


def _moeda(valor):
    return f"R$ {valor:,.2f}".translate(str.maketrans(".,", ",."))


def _data(valor):
    if valor is None:
        return "—"
    return valor.astimezone(vendas.FUSO).strftime("%d/%m/%Y %H:%M")


def _tabela(linhas, campos):
    dados = []
    for linha in linhas:
        registro = {}
        for campo, rotulo in campos.items():
            valor = linha.get(campo)
            if valor is not None:
                if campo.endswith("_em"):
                    valor = _data(valor)
                elif campo in ("preco_unitario", "custo_unitario", "desconto", "total", "valor", "liquidado"):
                    valor = _moeda(valor)
            registro[rotulo] = valor
        dados.append(registro)
    st.dataframe(dados, hide_index=True, width="stretch")


def _identificacao_comprovante(venda):
    campos = {
        "Venda": f"#{venda['id']}",
        "Situação": vendas.SITUACOES[venda["situacao"]],
        "Cliente": venda["cliente"] or "Sem cliente identificado",
        "Faturamento": _data(venda["faturada_em"]),
        "Referência de faturamento": venda["referencia_faturamento"] or "—",
        "Registrada por": venda["responsavel"],
    }
    if venda["responsavel_faturamento"]:
        campos["Faturada por"] = venda["responsavel_faturamento"]
    if venda["cancelada_em"]:
        campos["Cancelamento"] = _data(venda["cancelada_em"])
    return campos


def comprovante_html(venda):
    """Monta o comprovante de uma venda consultada pelo serviço autorizado."""
    if venda["faturada_em"] is None:
        raise vendas.VendaErro("O comprovante está disponível após o faturamento.")
    dados = "".join(f"<dt>{rotulo}</dt><dd>{escape(valor)}</dd>"
                    for rotulo, valor in _identificacao_comprovante(venda).items())
    colunas = "".join(f"<th scope='col'>{rotulo}</th>" for rotulo in _ITENS_COMERCIAIS.values())
    linhas = []
    for item in venda["itens"]:
        valores = [item["produto"], item["sku"], str(item["quantidade"]),
                   *(_moeda(item[campo]) for campo in ("preco_unitario", "desconto", "total"))]
        linhas.append("<tr>" + "".join(f"<td>{escape(valor)}</td>" for valor in valores) + "</tr>")
    aviso = "<p><strong>VENDA CANCELADA</strong></p>" if venda["situacao"] == "cancelada" else ""
    return f"""<!doctype html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Comprovante da venda #{venda['id']}</title>
<style>
body {{ font: 1rem system-ui, sans-serif; margin: 2rem auto; max-width: 56rem; padding: 0 1rem; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border-bottom: 1px solid #bbb; padding: .5rem; text-align: left; }}
dt {{ font-weight: bold; }} dd {{ margin: 0 0 .5rem; }}
tr {{ break-inside: avoid; }}
</style></head>
<body><h1>RauvoTech ERP</h1><h2>Comprovante comercial não fiscal</h2>
{aviso}<p>Este comprovante não comprova pagamento.</p><dl>{dados}</dl>
<table><thead><tr>{colunas}</tr></thead><tbody>{''.join(linhas)}</tbody></table>
<p><strong>Total líquido {_moeda(venda['total'])}</strong></p>
</body></html>"""


def _comprovante(venda, chave):
    with st.expander("Comprovante comercial"):
        if venda["situacao"] == "cancelada":
            st.warning("Venda cancelada.")
        st.caption("Comprovante comercial não fiscal. Este documento não comprova pagamento.")
        for rotulo, valor in _identificacao_comprovante(venda).items():
            st.text(f"{rotulo}  {valor}")
        _tabela(venda["itens"], _ITENS_COMERCIAIS)
        st.write(f"Total líquido {_moeda(venda['total'])}")
        st.download_button("Baixar comprovante (HTML)", comprovante_html(venda), on_click="ignore",
                           file_name=f"venda-{venda['id']}.html", mime="text/html", key=f"{chave}:comprovante")


def _cadastro(usuario, entidade, rotulo, chave):
    busca = st.text_input(f"Buscar {rotulo.lower()}", key=f"{chave}:busca")
    linhas = cadastros.listar(usuario, entidade, busca, True, limite=51)
    if len(linhas) > 50:
        st.caption("Mostrando os primeiros 50 resultados. Refine a pesquisa para encontrar outros registros.")
    por_id = {linha["id"]: linha for linha in linhas[:50]}
    nomes = {id_: f"{linha['nome']} ({linha.get('sku') or id_})" for id_, linha in por_id.items()}
    id_ = st.selectbox(rotulo, list(por_id), format_func=nomes.__getitem__, index=None, key=chave)
    return por_id.get(id_)


def _novo(usuario, chave):
    anonima = st.checkbox("Venda sem cliente identificado", key=f"{chave}:anonima")
    cliente = None if anonima else _cadastro(usuario, "clientes", "Cliente", f"{chave}:cliente")
    produto = _cadastro(usuario, "produtos", "Produto", f"{chave}:produto")
    itens = st.session_state.setdefault(f"{chave}:itens", [])
    if produto is not None:
        produto_id = produto["id"]
        sugestao = vendas.sugerir_custo(usuario, produto_id)
        if sugestao is None:
            st.info("Sem aquisição válida. Informe o custo unitário.")
        else:
            st.caption("Custo sugerido pela última aquisição válida. Confirme ou ajuste o valor.")
        with st.form(f"{chave}:item:{produto_id}"):
            quantidade = st.number_input("Quantidade", min_value=1, max_value=estoque.MAX_QUANTIDADE, step=1)
            preco = st.text_input("Preço unitário", value=f"{produto['preco_venda']:.2f}".replace(".", ","))
            custo = st.text_input("Custo unitário", value="" if sugestao is None else f"{sugestao:.2f}".replace(".", ","))
            desconto = st.text_input("Desconto total do item", value="0,00")
            adicionar = st.form_submit_button("Adicionar item")
        if adicionar:
            item = vendas.validar_item(produto_id, quantidade, preco, custo, desconto)
            itens.append((item, produto["nome"], produto["sku"]))

    if not itens:
        return
    _tabela([dict(vars(item), produto=nome, sku=sku, total=item.total) for item, nome, sku in itens],
            dict(_ITENS_COMERCIAIS, custo_unitario="Custo unitário"))
    st.write(f"Total do orçamento {_moeda(sum(item.total for item, _, _ in itens))}")
    if st.button("Remover último item", key=f"{chave}:remover"):
        itens.pop()
        st.rerun()
    with st.form(f"{chave}:registrar"):
        registrar = st.form_submit_button("Registrar orçamento", type="primary", disabled=not anonima and cliente is None)
    if registrar:
        venda_id = vendas.registrar(usuario, cliente["id"] if cliente else None, [item for item, _, _ in itens])
        itens.clear()
        _sucesso(chave, f"Orçamento #{venda_id} registrado.")


def _detalhes(venda):
    st.subheader(f"Venda #{venda['id']}")
    cliente = venda["cliente"] or "Sem cliente identificado"
    if venda.get("cliente_ativo") is False:
        cliente += " (inativo)"
    st.text(f"{cliente} · {vendas.SITUACOES[venda['situacao']]} · {_moeda(venda['total'])}")
    st.text(f"Orçamento registrado em {_data(venda['criada_em'])} por {venda['responsavel']}")
    if venda["pedido_em"]:
        st.text(f"Pedido confirmado em {_data(venda['pedido_em'])}")
    if venda["faturada_em"]:
        operador = venda["responsavel_faturamento"]
        st.text(f"Faturada em {_data(venda['faturada_em'])}" + (f" por {operador}" if operador else ""))
        if venda["referencia_faturamento"]:
            st.text(f"Referência {venda['referencia_faturamento']}")
    if venda["cancelada_em"]:
        operador = venda.get("responsavel_cancelamento")
        st.text(f"Cancelada em {_data(venda['cancelada_em'])}" + (f" por {operador}" if operador else ""))
        if venda.get("motivo_cancelamento"):
            st.text(venda["motivo_cancelamento"])
    _tabela(venda["itens"], dict(_ITENS_COMERCIAIS, custo_unitario="Custo unitário", produto_ativo="Ativo"))
    with st.expander("Saídas e estornos"):
        if venda["movimentos"]:
            _tabela(venda["movimentos"], {
                "id": "Movimento", "item_venda_id": "Item", "tipo": "Tipo", "produto_id": "Produto (ID)",
                "quantidade": "Quantidade", "localizacao": "Localização", "estorno_de_id": "Estorno de",
                "ocorrida_em": "Ocorrência", "responsavel": "Responsável", "motivo": "Justificativa",
            })
        else:
            st.info("Nenhuma movimentação registrada.")
    with st.expander("Contas a receber"):
        if venda["titulos"]:
            _tabela(venda["titulos"], {
                "id": "Título", "valor": "Valor", "liquidado": "Liquidado", "competencia_em": "Competência",
                "vencimento_em": "Vencimento", "responsavel": "Responsável", "cancelado_em": "Cancelado em",
                "responsavel_cancelamento": "Cancelado por", "motivo_cancelamento": "Justificativa",
            })
        else:
            st.info("Nenhum título vinculado.")


def _faturamento(usuario, venda, chave):
    itens = venda["itens"]
    if not itens or any(not item["produto_ativo"] for item in itens):
        st.warning("O faturamento exige itens com produtos ativos.")
        return False
    posicoes = estoque.listar_locais_em_lote(usuario, [item["produto_id"] for item in itens])
    nomes = {i["produto_id"]: f"{i['produto']} ({i['sku']})" for i in itens}
    locais = {}
    for item in itens:
        saldos = {linha["localizacao"]: linha["saldo"] for linha in posicoes[item["produto_id"]]}
        locais[item["id"]] = st.selectbox(
            f"{nomes[item['produto_id']]} · item #{item['id']} · {item['quantidade']} un.",
            list(saldos), index=None, format_func=lambda local, saldos=saldos: f"{local} · {saldos[local]} un.",
            key=f"{chave}:local:{item['id']}",
        )
    chave_conferencia = f"{chave}:conferencia"
    if st.button("Conferir disponibilidade", key=f"{chave}:conferir", disabled=not all(locais.values())):
        st.session_state.pop(chave_conferencia, None)
        st.session_state[chave_conferencia] = vendas.conferir_faturamento(usuario, venda["id"], locais)
    conferencia = st.session_state.get(chave_conferencia)
    if conferencia is None or dict(conferencia.locais) != locais or conferencia.pedido_em != venda["pedido_em"]:
        return False
    _tabela([dict(vars(p), produto=nomes[p.produto_id]) for p in conferencia.posicoes],
            {"produto": "Produto", "localizacao": "Localização", "quantidade": "Total a baixar", "saldo": "Disponível"})
    suficiente = all(p.saldo >= p.quantidade for p in conferencia.posicoes)
    if not suficiente:
        st.warning("Saldo insuficiente para a combinação de itens e localizações escolhida.")
    with st.form(f"{chave}:faturar"):
        referencia = st.text_input("Referência de faturamento")
        vencimento = st.date_input("Vencimento da conta a receber", value=None, format="DD/MM/YYYY",
                                   disabled=venda["total"] == 0)
        faturar = st.form_submit_button("Faturar pedido", type="primary", disabled=not suficiente)
    if faturar:
        vendas.faturar(usuario, venda["id"], conferencia, referencia, vencimento)
        st.session_state.pop(chave_conferencia, None)
        return True
    return False


def _operacoes(usuario, venda, chave):
    situacao = venda["situacao"]
    chave = f"{chave}:{situacao}"
    if situacao == "orcamento":
        with st.form(f"{chave}:pedido"):
            st.caption("A disponibilidade de estoque será confirmada no faturamento.")
            confirmar = st.form_submit_button("Confirmar pedido")
        if confirmar:
            vendas.confirmar_pedido(usuario, venda["id"])
            return "Pedido confirmado."
    if situacao == "pedido":
        with st.expander("Faturar pedido", expanded=True):
            if _faturamento(usuario, venda, chave):
                return "Venda faturada."
    with st.expander("Cancelar venda"):
        with st.form(f"{chave}:cancelar"):
            motivo = st.text_area("Justificativa do cancelamento")
            confirmado = st.checkbox("Confirmo o cancelamento integral desta venda e de seus efeitos.")
            cancelar = st.form_submit_button("Cancelar venda")
        if cancelar:
            vendas.cancelar(usuario, venda["id"], situacao, motivo, confirmado=confirmado)
            return "Venda cancelada."
    return None


def _sucesso(chave, mensagem):
    st.session_state[f"{chave}:mensagem"] = mensagem
    st.rerun()


def _consultar(usuario, chave, gravar):
    busca = st.text_input("Pesquisar por ID, cliente ou referência de faturamento", key=f"{chave}:busca")
    situacao = st.selectbox("Situação", [None, *vendas.SITUACOES], key=f"{chave}:situacao",
                            format_func=lambda valor: vendas.SITUACOES.get(valor, "Todas"))
    col_inicio, col_fim = st.columns(2)
    inicio = col_inicio.date_input("Criada a partir de", value=None, format="DD/MM/YYYY", key=f"{chave}:inicio")
    fim = col_fim.date_input("Criada até", value=None, format="DD/MM/YYYY", key=f"{chave}:fim")
    filtros = (busca, situacao, inicio, fim)
    estado = st.session_state
    if estado.get(f"{chave}:filtros") != filtros:
        estado[f"{chave}:pagina"] = 0
        estado[f"{chave}:filtros"] = filtros
    pagina = estado[f"{chave}:pagina"]
    linhas = vendas.listar(usuario, busca, situacao=situacao, inicio=inicio, fim=fim, deslocamento=25 * pagina)
    anterior, status, proxima = st.columns(3)
    anterior.button("Anterior", disabled=pagina == 0, key=f"{chave}:anterior",
                    on_click=estado.__setitem__, args=(f"{chave}:pagina", pagina - 1))
    status.write(f"Página {pagina + 1}")
    proxima.button("Próxima", disabled=len(linhas) <= 25, key=f"{chave}:proxima",
                   on_click=estado.__setitem__, args=(f"{chave}:pagina", pagina + 1))
    if not linhas:
        st.info("Nenhuma venda encontrada.")
        return
    _tabela([dict(linha, situacao=vendas.SITUACOES[linha["situacao"]],
                  cliente=linha["cliente"] or "Sem cliente identificado") for linha in linhas[:25]],
            {"id": "Venda", "cliente": "Cliente", "situacao": "Situação", "criada_em": "Criação", "total": "Total",
             "referencia_faturamento": "Referência"})
    nomes = {linha["id"]: f"#{linha['id']} · {linha['cliente'] or 'Sem cliente identificado'}" for linha in linhas[:25]}
    id_ = st.selectbox("Consultar detalhes", list(nomes), format_func=nomes.__getitem__,
                       index=None, key=f"{chave}:venda")
    if id_ is not None:
        venda = vendas.consultar(usuario, id_)
        _detalhes(venda)
        if venda["faturada_em"]:
            _comprovante(venda, f"{chave}:{id_}")
        if gravar and venda["situacao"] != "cancelada":
            mensagem = _operacoes(usuario, venda, f"{chave}:{id_}")
            if mensagem:
                _sucesso(chave, mensagem)


def mostrar_vendas(usuario):
    st.title("Vendas")
    if not vendas.pode(usuario):
        st.error("Seu perfil não tem permissão para consultar vendas.")
        return
    chave = f"vendas:{usuario.id}"
    gravar = vendas.pode(usuario, gravar=True)
    secao = "Consultar vendas"
    if gravar:
        secao = st.radio("Área", [secao, "Novo orçamento"], horizontal=True, key=f"{chave}:area")
    mensagem = st.session_state.pop(f"{chave}:mensagem", None)
    if mensagem:
        st.success(mensagem)
    try:
        if secao == "Novo orçamento":
            _novo(usuario, chave)
        else:
            _consultar(usuario, chave, gravar)
    except (vendas.VendaErro, cadastros.CadastroErro, estoque.EstoqueErro) as erro:
        st.error(str(erro))

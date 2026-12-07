"""Interface Streamlit do módulo Financeiro."""

import streamlit as st

from modules.apresentacao import data, moeda as _moeda, texto
from services import cadastros, financeiro


PAGINA = 25
CAIXA = {
    "recebimentos_brutos": "Recebimentos brutos",
    "estornos_recebimentos": "Estornos de recebimentos",
    "recebimentos_liquidos": "Recebimentos líquidos",
    "pagamentos_brutos": "Pagamentos brutos",
    "estornos_pagamentos": "Estornos de pagamentos",
    "pagamentos_liquidos": "Pagamentos líquidos",
    "saldo_periodo": "Movimentação líquida do período",
}


def _data(valor, horario=False):
    return data(valor, horario=horario, segundos=True, fuso=financeiro.FUSO)


def _opcao(rotulo, opcoes):
    return st.selectbox(rotulo, [None, *opcoes], format_func=lambda item: "Todas" if item is None else opcoes[item])


def _periodo(rotulo, chave, *, padrao=None):
    colunas = st.columns(2)
    return tuple(
        coluna.date_input(f"{rotulo} · {extremo}", value=padrao, format="DD/MM/YYYY", key=f"{chave}_{extremo}")
        for coluna, extremo in zip(colunas, ("Início", "Fim"))
    )


def _id(rotulo, chave):
    valor = st.text_input(rotulo, key=chave).strip()
    if not valor:
        return None
    if len(valor) > 19 or not valor.isascii() or not valor.isdecimal():
        raise financeiro.FinanceiroErro("Informe um identificador numérico válido.")
    return int(valor)


def _pagina(chave, filtros):
    estado = f"{chave}_pagina"
    assinatura, pagina = st.session_state.get(estado, (None, 0))
    if assinatura != filtros:
        pagina = 0
        st.session_state[estado] = (filtros, pagina)
    return pagina


def _navegacao(chave, filtros, pagina, tem_proxima):
    estado = f"{chave}_pagina"
    colunas = st.columns(3)
    colunas[0].button("Anterior", key=f"{chave}_anterior", disabled=pagina == 0,
                      on_click=st.session_state.__setitem__, args=(estado, (filtros, pagina - 1)))
    colunas[1].write(f"Página {pagina + 1}")
    colunas[2].button("Próxima", key=f"{chave}_proxima", disabled=not tem_proxima,
                      on_click=st.session_state.__setitem__, args=(estado, (filtros, pagina + 1)))


def _paginada(consulta, chave, filtros):
    pagina = _pagina(chave, filtros)
    linhas = consulta(limite=PAGINA + 1, deslocamento=pagina * PAGINA, **filtros)
    _navegacao(chave, filtros, pagina, len(linhas) > PAGINA)
    return linhas[:PAGINA]


def _documento(linha):
    rotulo = financeiro.ORIGENS[linha["origem"]]
    if linha["documento_id"] is not None:
        rotulo += f" nº {linha['documento_id']}"
    if linha["referencia"]:
        rotulo += f" · {linha['referencia']}"
    return rotulo


def _conta(titulo):
    return {
        "Título": titulo["id"], "Descrição": titulo["descricao"], "Tipo": financeiro.TIPOS[titulo["tipo"]],
        "Origem e documento": _documento(titulo), "Cliente ou fornecedor": texto(titulo["contraparte"]),
        "Valor original": _moeda(titulo["valor"]), "Liquidado líquido": _moeda(titulo["liquidado"]),
        "Pendente": _moeda(titulo["pendente"]), "Situação financeira": financeiro.SITUACOES[titulo["situacao"]],
        "Situação do vencimento": texto(titulo["vencimento"]), "Competência": _data(titulo["competencia_em"]),
        "Vencimento": _data(titulo["vencimento_em"]), "Registro": _data(titulo["criado_em"], True),
        "Responsável": texto(titulo["responsavel"]), "Cancelado em": _data(titulo["cancelado_em"], True),
        "Cancelado por": texto(titulo["responsavel_cancelamento"]),
        "Motivo do cancelamento": texto(titulo["motivo_cancelamento"]),
    }


def _movimento(linha):
    return {
        "Movimento": linha["id"], "Título": linha["lancamento_id"], "Origem e documento": _documento(linha),
        "Descrição": linha["descricao"], "Tipo": financeiro.TIPOS[linha["tipo"]],
        "Natureza": financeiro.NATUREZAS[linha["natureza"]], "Valor": _moeda(linha["valor"]),
        "Efeito no caixa": _moeda(linha["efeito_caixa"]), "Meio": texto(linha["meio"]),
        "Ocorrência": _data(linha["ocorrida_em"], True), "Registro": _data(linha["registrada_em"], True),
        "Responsável": texto(linha["responsavel"]), "Motivo": texto(linha["motivo"]),
        "Movimento original": texto(linha["estorno_de_id"]), "Estornado por": texto(linha["estornado_por"]),
    }


def _sucesso(mensagem):
    st.session_state["financeiro_sucesso"] = mensagem
    st.rerun()


def _operacoes(usuario, titulo, movimentos):
    if not financeiro.pode(usuario, gravar=True) or titulo["situacao"] in {"cancelado", "inconsistente"}:
        return
    titulo_id, revisao = titulo["id"], titulo["revisao"]
    chave = f"fin_{usuario.id}_{titulo_id}_{revisao}"
    if titulo["pendente"] > 0:
        acao = "Registrar pagamento" if titulo["tipo"] == "a_pagar" else "Registrar recebimento"
        with st.form(f"{chave}_liquidar"):
            st.subheader(acao)
            valor = st.text_input("Valor em reais")
            meio = st.selectbox("Meio", financeiro.MEIOS, index=None, placeholder="Selecione o meio")
            confirmado = st.checkbox("Confirmo a liquidação")
            if st.form_submit_button(acao):
                financeiro.liquidar(usuario, titulo_id, valor, meio, revisao, confirmado=confirmado)
                _sucesso("Liquidação registrada.")

    elegiveis = {
        m["id"]: f"#{m['id']} · {_moeda(m['valor'])} · {_data(m['ocorrida_em'], True)}"
        for m in movimentos if m["natureza"] == "liquidacao" and m["estornado_por"] is None
    }
    if elegiveis:
        with st.form(f"{chave}_estornar"):
            st.subheader("Estorno de liquidação")
            original = st.selectbox("Liquidação desta página", elegiveis, format_func=elegiveis.get,
                                    index=None, placeholder="Selecione a liquidação")
            motivo = st.text_area("Justificativa do estorno")
            confirmado = st.checkbox("Confirmo o estorno integral desta liquidação")
            if st.form_submit_button("Registrar estorno"):
                financeiro.estornar(usuario, original, motivo, confirmado=confirmado)
                _sucesso("Estorno registrado.")

    if titulo["origem"] != "avulso":
        modulo = {"compra": "Compras", "venda": "Vendas", "ordem_servico": "Ordens de Serviço"}[titulo["origem"]]
        st.info(f"Para cancelar este título, solicite o cancelamento no módulo {modulo}.")
    elif titulo["liquidado"] != 0:
        st.info("Estorne as liquidações efetivas antes de cancelar o lançamento.")
    else:
        with st.form(f"{chave}_cancelar"):
            st.subheader("Cancelamento de lançamento")
            motivo = st.text_area("Motivo do cancelamento")
            confirmado = st.checkbox("Confirmo o cancelamento deste lançamento avulso")
            if st.form_submit_button("Cancelar lançamento"):
                financeiro.cancelar(usuario, titulo_id, motivo, confirmado=confirmado)
                _sucesso("Lançamento cancelado.")


def _contas(usuario, tipo):
    chave = f"fin_{tipo}"
    with st.expander("Filtros"):
        filtros = dict(
            id=_id("Identificador do título", chave), descricao=st.text_input("Descrição"),
            contraparte=st.text_input("Cliente ou fornecedor"), tipo=tipo,
            origem=_opcao("Origem", financeiro.ORIGENS), situacao=_opcao("Situação financeira", financeiro.SITUACOES),
            competencia=_periodo("Competência", f"{chave}_competencia"),
            vencimento=_periodo("Vencimento", f"{chave}_vencimento"),
            vencidos=st.checkbox("Somente vencidos"), cancelados=st.checkbox("Incluir cancelados"),
        )
    linhas = _paginada(lambda **dados: financeiro.listar(usuario, **dados), chave, filtros)
    st.subheader("Resultados")
    if not linhas:
        st.info("Nenhum título encontrado com os filtros atuais.")
        return
    st.dataframe([_conta(linha) for linha in linhas], hide_index=True)
    opcoes = {linha["id"]: f"#{linha['id']} · {linha['descricao']}" for linha in linhas}
    selecionado = st.selectbox("Detalhes do título", opcoes, format_func=opcoes.get, index=None,
                               placeholder="Selecione um título", key=f"{chave}_titulo")
    if selecionado is None:
        return
    chave_historico = f"{chave}_historico"
    filtros_historico = {"id": selecionado}
    pagina = _pagina(chave_historico, filtros_historico)
    titulo, movimentos = financeiro.consultar_detalhe(
        usuario, selecionado, limite=PAGINA + 1, deslocamento=pagina * PAGINA,
    )
    st.subheader(f"Título #{selecionado}")
    st.dataframe([{"Campo": k, "Valor": texto(v)} for k, v in _conta(titulo).items()], hide_index=True)
    if titulo["situacao"] == "inconsistente":
        st.error("Histórico financeiro inconsistente. Solicite a revisão do título.")
    st.subheader("Histórico do título")
    _navegacao(chave_historico, filtros_historico, pagina, len(movimentos) > PAGINA)
    movimentos = movimentos[:PAGINA]
    if movimentos:
        st.dataframe([_movimento(linha) for linha in movimentos], hide_index=True)
    else:
        st.info("Nenhuma movimentação registrada para este título.")
    _operacoes(usuario, titulo, movimentos)


def _historico(usuario):
    with st.expander("Filtros"):
        filtros = dict(
            periodo=_periodo("Ocorrência", "fin_ocorrencia"), tipo=_opcao("Tipo", financeiro.TIPOS),
            natureza=_opcao("Natureza", financeiro.NATUREZAS),
            meio=_opcao("Meio", {meio: meio for meio in financeiro.MEIOS}),
            origem=_opcao("Origem", financeiro.ORIGENS), busca=st.text_input("Título, documento ou descrição"),
        )
    linhas = _paginada(lambda **dados: financeiro.listar_movimentos(usuario, **dados), "fin_movimentos", filtros)
    st.subheader("Resultados")
    if linhas:
        st.dataframe([_movimento(linha) for linha in linhas], hide_index=True)
    else:
        st.info("Nenhuma movimentação encontrada com os filtros atuais.")


def _novo(usuario):
    tipo = st.radio("Tipo de lançamento", ["a_receber", "a_pagar"], horizontal=True,
                    format_func={"a_receber": "Receita avulsa", "a_pagar": "Despesa avulsa"}.get)
    entidade, rotulo = ("clientes", "cliente") if tipo == "a_receber" else ("fornecedores", "fornecedor")
    busca = st.text_input(f"Pesquisar {rotulo} ativo", key=f"fin_busca_{tipo}")
    registros = cadastros.listar(usuario, entidade, busca, True, limite=26)
    if len(registros) > 25:
        st.caption(f"Refine a pesquisa para localizar outros cadastros de {entidade}.")
    opcoes = {r["id"]: f"{r['nome']} (#{r['id']})" for r in registros[:25]}
    contraparte = st.selectbox(rotulo.capitalize(), [None, *opcoes], key=f"fin_contraparte_{tipo}",
                              format_func=lambda item: opcoes.get(item, "Sem contraparte"))
    chave = f"fin_novo_{usuario.id}_{tipo}"
    versao = st.session_state.get(chave, 0)
    with st.form(f"{chave}_{versao}"):
        descricao = st.text_input("Descrição")
        valor = st.text_input("Valor em reais")
        competencia = st.date_input("Competência", value=financeiro.hoje(), format="DD/MM/YYYY")
        vencimento = st.date_input("Vencimento", value=financeiro.hoje(), format="DD/MM/YYYY")
        confirmado = st.checkbox("Confirmo a criação deste lançamento avulso")
        if st.form_submit_button("Criar lançamento"):
            titulo_id = financeiro.criar(usuario, tipo, descricao, valor, competencia, vencimento,
                                         confirmado=confirmado, **{rotulo: contraparte})
            st.session_state[chave] = versao + 1
            _sucesso(f"Lançamento #{titulo_id} criado.")


def _resumo(usuario):
    dia = financeiro.hoje()
    inicio, fim = st.columns(2)
    data_inicio = inicio.date_input("Início do período", value=dia.replace(day=1), format="DD/MM/YYYY")
    data_fim = fim.date_input("Fim do período", value=dia, format="DD/MM/YYYY")
    indicadores = st.container()
    exibir_diario = st.checkbox("Exibir fluxo diário")
    dados = financeiro.resumo(
        usuario, data_inicio, data_fim, com_diario=exibir_diario,
    )
    with indicadores:
        st.subheader("Posição atual")
        for coluna, (tipo, nome) in zip(st.columns(2), financeiro.TIPOS.items()):
            posicao = dados["posicao"].get(tipo, {})
            coluna.metric(f"{nome} em aberto", _moeda(posicao.get("aberto", 0)))
            coluna.metric(f"{nome} vencido", _moeda(posicao.get("vencido", 0)))
        st.subheader("Fluxo de caixa no período")
        caixa = dados["caixa"]
        campos = {
            "anterior": "Acumulado anterior ao período", "saldo_inicial": "Saldo inicial calculado", **CAIXA,
            "saldo_final": "Saldo final calculado · acumulado até o fim do período",
        }
        st.table([{"Indicador": rotulo, "Valor": _moeda(caixa[campo])} for campo, rotulo in campos.items()])
        st.caption("O acumulado parte de zero antes da primeira movimentação e representa o caixa registrado no ERP.")
    if exibir_diario:
        if dados["dias"]:
            st.dataframe([{"Dia": linha["dia"].strftime("%d/%m/%Y"), **{
                nome: _moeda(linha[campo]) for campo, nome in CAIXA.items()
            }} for linha in dados["dias"]], hide_index=True)
        else:
            st.info("Nenhuma movimentação no período.")
    st.subheader("Reconhecimento operacional por competência")
    st.table([
        {"Tipo": nome, "Total registrado": _moeda(posicao.get("bruto", 0)),
         "Cancelado": _moeda(posicao.get("cancelado", 0)), "Líquido de cancelamentos": _moeda(posicao.get("liquido", 0))}
        for tipo, nome in (("a_receber", "Receitas"), ("a_pagar", "Obrigações e desembolsos"))
        for posicao in [dados["competencia"].get(tipo, {})]
    ])
    st.caption("O resumo reflete a situação atual dos títulos. Obrigações podem incluir aquisição de estoque. "
               "A apuração de resultado contábil exigiria dados de custos e outros ajustes.")


def mostrar_financeiro(usuario):
    st.title("Financeiro")
    if not financeiro.pode(usuario):
        st.warning("Seu perfil não tem acesso ao Financeiro.")
        return
    if mensagem := st.session_state.pop("financeiro_sucesso", None):
        st.success(mensagem)
    areas = {
        "Resumo": _resumo,
        "Contas a pagar": lambda u: _contas(u, "a_pagar"),
        "Contas a receber": lambda u: _contas(u, "a_receber"),
        "Movimentações financeiras": _historico,
    }
    if financeiro.pode(usuario, gravar=True):
        areas["Novo lançamento"] = _novo
    area = st.radio("Área financeira", list(areas), horizontal=True)
    try:
        areas[area](usuario)
    except (financeiro.FinanceiroErro, cadastros.CadastroErro) as erro:
        st.error(str(erro))

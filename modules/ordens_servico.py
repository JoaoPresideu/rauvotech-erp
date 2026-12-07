"""Página autenticada e documento comercial de ordens de serviço."""

from html import escape

import streamlit as st

from modules.apresentacao import texto
from modules.vendas import _cadastro, _data, _moeda, _tabela
from services import cadastros, estoque, ordens_servico as os

_ITENS = {"tipo": "Tipo", "nome": "Item", "quantidade": "Quantidade",
          "preco_unitario": "Preço unitário", "desconto": "Desconto", "total": "Total líquido"}


def _itens(ordem):
    return [dict(i, tipo="Peça" if i["produto_id"] is not None else "Serviço") for i in ordem["itens"]]


def _identificacao(ordem):
    campos = {
        "OS": f"#{ordem['id']}", "Situação": os.SITUACOES[ordem["situacao"]],
        "Cliente": ordem["cliente"], "Equipamento": ordem["equipamento"],
        "Número de série": ordem["numero_serie"], "Problema relatado": ordem["problema"],
        "Diagnóstico": ordem["diagnostico"], "Técnico": ordem["tecnico"],
        "Aberta em": _data(ordem["aberta_em"]), "Aberta por": ordem["responsavel"],
    }
    for campo, rotulo in (("concluida_em", "Conclusão"), ("entregue_em", "Entrega"),
                          ("cancelada_em", "Cancelamento")):
        if ordem[campo]:
            campos[rotulo] = _data(ordem[campo])
    for evento in ordem["historico"]:
        if evento["situacao_nova"] in ("em_diagnostico", "aguardando_aprovacao", "em_execucao"):
            campos[os.SITUACOES[evento["situacao_nova"]]] = _data(evento["ocorrida_em"])
    if ordem["situacao"] == "cancelada":
        campos["Cancelada por"] = ordem["responsavel_cancelamento"]
        campos["Justificativa"] = ordem["motivo_cancelamento"]
    return {rotulo: texto(valor) for rotulo, valor in campos.items()}


def _tipo_documento(ordem):
    if ordem["concluida_em"]:
        return "Ordem de serviço concluída"
    return "Orçamento de ordem de serviço" if ordem["itens"] else "Registro de ordem de serviço"


def comprovante_html(ordem):
    dados = "".join(f"<dt>{escape(rotulo)}</dt><dd>{escape(str(valor))}</dd>"
                    for rotulo, valor in _identificacao(ordem).items())
    colunas = "".join(f"<th scope='col'>{escape(rotulo)}</th>" for rotulo in _ITENS.values())
    linhas = []
    for item in _itens(ordem):
        valores = [item["tipo"], item["nome"], str(item["quantidade"]),
                   *(_moeda(item[campo]) for campo in ("preco_unitario", "desconto", "total"))]
        linhas.append("<tr>" + "".join(f"<td>{escape(valor)}</td>" for valor in valores) + "</tr>")
    aviso = "<p><strong>ORDEM CANCELADA</strong></p>" if ordem["situacao"] == "cancelada" else ""
    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<title>Ordem de serviço {escape(str(ordem['id']))}</title>
<style>
body {{ font: 1rem system-ui, sans-serif; margin: 2rem auto; max-width: 56rem; padding: 0 1rem; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border-bottom: 1px solid #bbb; padding: .5rem; text-align: left; }}
dt {{ font-weight: bold; }} dd {{ margin: 0 0 .5rem; white-space: pre-wrap; }}
tr {{ break-inside: avoid; }}
</style></head><body>
<h1>RauvoTech ERP</h1><h2>{_tipo_documento(ordem)}</h2>
{aviso}<p>Documento comercial não fiscal. Não comprova pagamento.</p><dl>{dados}</dl>
<table><thead><tr>{colunas}</tr></thead><tbody>{''.join(linhas)}</tbody></table>
<p><strong>Total líquido {_moeda(ordem['total'])}</strong></p>
</body></html>"""


def _tecnico(usuario, chave, ordem=None):
    busca = st.text_input("Buscar técnico por nome ou ID", key=f"{chave}:busca")
    linhas = os.listar_tecnicos(usuario, busca)
    if len(linhas) > 50:
        st.caption("Mostrando 50 técnicos. Refine a busca para encontrar outros resultados.")
    nomes = {t["id"]: f"{t['nome']} (#{t['id']})" for t in linhas[:50]}
    atual = ordem["tecnico_id"] if ordem else None
    if atual is not None:
        nomes.setdefault(atual, f"{ordem['tecnico']} (#{atual}, atual)")
    opcoes = [None, *nomes]
    return st.selectbox("Técnico", opcoes, index=opcoes.index(atual), key=chave,
                        format_func=lambda id_: nomes.get(id_, "Sem técnico definido"))


def _nova(usuario, chave):
    cliente = _cadastro(usuario, "clientes", "Cliente", f"{chave}:cliente")
    tecnico = _tecnico(usuario, f"{chave}:tecnico")
    with st.form(f"{chave}:abrir", clear_on_submit=True):
        equipamento = st.text_input("Equipamento")
        serie = st.text_input("Número de série (opcional)")
        problema = st.text_area("Problema relatado")
        abrir = st.form_submit_button("Abrir OS", type="primary", disabled=cliente is None)
    if abrir:
        id_ = os.abrir(usuario, cliente["id"], equipamento, problema, numero_serie=serie, tecnico_id=tecnico)
        return f"OS #{id_} aberta."
    return None


def _detalhes(ordem, chave, gravar):
    st.subheader(f"Ordem de serviço #{ordem['id']}")
    for rotulo, valor in _identificacao(ordem).items():
        st.text(f"{rotulo}  {valor}")
    campos = dict(_ITENS, custo_unitario="Custo unitário") if gravar else _ITENS
    _tabela(_itens(ordem), campos)
    st.write(f"Total líquido {_moeda(ordem['total'])}")
    with st.expander("Histórico de situações"):
        if not any(h["situacao_anterior"] is None for h in ordem["historico"]):
            st.info("Esta OS anterior à auditoria pode ter etapas sem registro de eventos.")
        _tabela([dict(h, situacao_anterior=os.SITUACOES.get(h["situacao_anterior"], "—"),
                      situacao_nova=os.SITUACOES[h["situacao_nova"]], observacao=h["observacao"] or "—")
                 for h in ordem["historico"]],
                {"situacao_anterior": "De", "situacao_nova": "Para", "ocorrida_em": "Data",
                 "responsavel": "Responsável", "observacao": "Observação"},
                vazio="Nenhuma mudança de situação registrada.")
    with st.expander("Movimentações de estoque"):
        _tabela([dict(m, estorno_de_id=str(m["estorno_de_id"] or "—"), motivo=m["motivo"] or "—")
                 for m in ordem["movimentos"]],
                {"id": "Movimento", "produto_id": "Produto", "tipo": "Tipo", "quantidade": "Quantidade",
                 "localizacao": "Localização", "estorno_de_id": "Estorno de", "responsavel": "Responsável",
                 "ocorrida_em": "Data", "motivo": "Motivo"}, vazio="Nenhuma movimentação registrada.")
    with st.expander("Contas a receber"):
        titulos = [dict(t, total=max(t["valor"] - t["liquidado"], 0) if t["cancelado_em"] is None else 0,
                        responsavel_cancelamento=t["responsavel_cancelamento"] or "—",
                        motivo_cancelamento=t["motivo_cancelamento"] or "—")
                   for t in ordem["titulos"]]
        _tabela(titulos, {"id": "Título", "valor": "Valor", "liquidado": "Recebido", "total": "Pendente",
                          "competencia_em": "Competência", "vencimento_em": "Vencimento",
                          "responsavel": "Responsável", "cancelado_em": "Cancelamento",
                          "responsavel_cancelamento": "Cancelado por", "motivo_cancelamento": "Justificativa"},
                vazio="Nenhum título vinculado.")
    with st.expander("Comprovante comercial"):
        st.write(_tipo_documento(ordem))
        st.caption("Documento comercial não fiscal. Os nomes são obtidos dos cadastros atuais.")
        st.download_button("Baixar comprovante (HTML)", comprovante_html(ordem), on_click="ignore",
                           file_name=f"os-{ordem['id']}.html", mime="text/html", key=f"{chave}:html")


def _diagnostico(usuario, ordem, chave, rascunho):
    with st.expander("Diagnóstico", expanded=True):
        tecnico = _tecnico(usuario, f"{chave}:tecnico", ordem)
        with st.form(f"{chave}:diagnostico"):
            diagnostico = st.text_area("Diagnóstico", value=ordem["diagnostico"] or "")
            salvar = st.form_submit_button("Salvar diagnóstico e técnico")
        if salvar:
            os.salvar_diagnostico(usuario, ordem["id"], ordem["revisao"], tecnico, diagnostico)
            rascunho["revisao"] = ordem["revisao"] + 1
            return "Diagnóstico atualizado."
    return None


def _orcamento(usuario, ordem, chave, rascunho):
    with st.expander("Preparar orçamento", expanded=True):
        st.caption("Ao enviar, os itens tornam-se definitivos. Para alterar ou rejeitar um orçamento registrado, "
                   "cancele a OS com justificativa e abra outra.")
        itens = rascunho["itens"]
        entidade = st.radio("Tipo de item", ["produtos", "servicos"], horizontal=True, key=f"{chave}:tipo",
                            format_func=lambda tipo: "Peça" if tipo == "produtos" else "Serviço")
        peca = entidade == "produtos"
        cadastro = _cadastro(usuario, entidade, "Produto" if peca else "Serviço", f"{chave}:{entidade}")
        if cadastro:
            id_ = cadastro["id"]
            sugestao = os.sugerir_custo(usuario, id_) if peca else None
            if peca:
                st.caption("Confirme ou ajuste o custo da última aquisição válida."
                           if sugestao is not None else "Sem aquisição válida. Informe o custo unitário.")
            else:
                st.caption("Informe o custo operacional estimado. Digite zero se for aplicável.")
            with st.form(f"{chave}:{entidade}:{id_}:item"):
                quantidade = st.number_input("Quantidade", min_value=1, max_value=estoque.MAX_QUANTIDADE, step=1)
                referencia = cadastro["preco_venda" if peca else "preco"]
                preco = st.text_input("Preço unitário", value=f"{referencia:.2f}".replace(".", ","))
                custo = st.text_input("Custo unitário", value="" if sugestao is None else f"{sugestao:.2f}".replace(".", ","))
                desconto = st.text_input("Desconto total do item", value="0,00")
                adicionar = st.form_submit_button("Adicionar ao rascunho")
            if adicionar:
                item = os.validar_item(id_ if peca else None, None if peca else id_, quantidade, preco, custo, desconto)
                itens.append((item, cadastro["nome"], "Peça" if peca else "Serviço"))
        if itens:
            _tabela([dict(vars(i), nome=nome, tipo=tipo, total=i.total) for i, nome, tipo in itens],
                    dict(_ITENS, custo_unitario="Custo unitário"))
            st.write(f"Total do rascunho {_moeda(sum(i.total for i, _, _ in itens))}")
            remover = st.selectbox("Item a remover", range(len(itens)), index=None, key=f"{chave}:item-remover",
                                   format_func=lambda i: f"{i + 1}. {itens[i][1]}",
                                   placeholder="Selecione um item do rascunho")
            if st.button("Remover item", key=f"{chave}:remover", disabled=remover is None):
                itens.pop(remover)
                st.rerun()
            pode_enviar = bool(ordem["tecnico_id"] and ordem["diagnostico"])
            if not pode_enviar:
                st.info("Salve o técnico e o diagnóstico para enviar o orçamento.")
            if st.button("Enviar para aprovação", key=f"{chave}:enviar", type="primary", disabled=not pode_enviar):
                os.enviar_orcamento(usuario, ordem["id"], rascunho["revisao"], [i for i, _, _ in itens])
                return "Orçamento registrado e aguardando aprovação."
    return None


def _conclusao(usuario, ordem, chave):
    with st.expander("Concluir OS", expanded=True):
        pecas = [i for i in ordem["itens"] if i["produto_id"] is not None]
        posicoes = estoque.listar_locais_em_lote(usuario, [item["produto_id"] for item in pecas]) if pecas else {}
        locais = {}
        for item in pecas:
            saldos = {linha["localizacao"]: linha["saldo"] for linha in posicoes[item["produto_id"]]}
            if not saldos:
                st.warning(f"Sem localização de estoque para {item['nome']}.")
            locais[item["id"]] = st.selectbox(
                f"{item['nome']} · item #{item['id']} · {item['quantidade']} un.", list(saldos), index=None,
                format_func=lambda local, saldos=saldos: f"{local} · {saldos[local]} un.",
                placeholder="Selecione uma localização" if saldos else "Nenhuma localização disponível",
                key=f"{chave}:local:{item['id']}",
            )
        if not pecas:
            st.caption("Esta OS contém somente serviços.")
        chave_conferencia = f"{chave}:conferencia"
        if st.button("Conferir disponibilidade", key=f"{chave}:conferir", disabled=not all(locais.values())):
            st.session_state.pop(chave_conferencia, None)
            st.session_state[chave_conferencia] = os.conferir_conclusao(usuario, ordem["id"], locais)
        conferencia = st.session_state.get(chave_conferencia)
        if conferencia is None or dict(conferencia.locais) != locais or conferencia.revisao != ordem["revisao"]:
            return None
        if conferencia.posicoes:
            nomes = {i["produto_id"]: i["nome"] for i in pecas}
            _tabela([dict(vars(p), nome=nomes[p.produto_id]) for p in conferencia.posicoes],
                    {"nome": "Peça", "localizacao": "Localização", "quantidade": "Total a baixar", "saldo": "Disponível"})
        suficiente = all(p.saldo >= p.quantidade for p in conferencia.posicoes)
        if not suficiente:
            st.warning("Saldo insuficiente nas localizações selecionadas.")
        with st.form(f"{chave}:concluir"):
            vencimento = st.date_input("Vencimento da conta a receber", value=None, format="DD/MM/YYYY") if ordem["total"] else None
            concluir = st.form_submit_button("Concluir OS", type="primary", disabled=not suficiente)
        if concluir:
            os.concluir(usuario, ordem["id"], conferencia, vencimento)
            st.session_state.pop(chave_conferencia, None)
            return "OS concluída."
    return None


def _operacoes(usuario, ordem, chave):
    situacao = ordem["situacao"]
    id_ = ordem["id"]
    chave_revisao = f"{chave}:{ordem['revisao']}"
    if situacao == "aberta" and st.button("Iniciar diagnóstico", key=f"{chave}:iniciar"):
        os.iniciar_diagnostico(usuario, id_)
        return "Diagnóstico iniciado."
    if situacao == "em_diagnostico":
        chave_rascunho = f"{chave}:rascunho"
        rascunho = st.session_state.setdefault(chave_rascunho, {"revisao": ordem["revisao"], "itens": []})
        if rascunho["revisao"] != ordem["revisao"]:
            st.warning("A OS foi atualizada. Revise o rascunho antes de enviá-lo.")
            if st.button("Usar rascunho com a revisão atual", key=f"{chave_revisao}:revisar"):
                rascunho["revisao"] = ordem["revisao"]
                st.rerun()
        else:
            mensagem = _diagnostico(usuario, ordem, chave_revisao, rascunho)
            if mensagem:
                return mensagem
            mensagem = _orcamento(usuario, ordem, chave_revisao, rascunho)
            if mensagem:
                st.session_state.pop(chave_rascunho, None)
                return mensagem
    if situacao == "aguardando_aprovacao":
        with st.form(f"{chave_revisao}:aprovar"):
            st.caption("A disponibilidade definitiva das peças será verificada na conclusão.")
            confirmado = st.checkbox("Confirmo que o cliente comunicou a aprovação do orçamento.")
            aprovar = st.form_submit_button("Registrar aprovação e iniciar execução")
        if aprovar:
            os.aprovar(usuario, id_, confirmado=confirmado)
            return "Aprovação registrada. OS em execução."
    if situacao == "em_execucao":
        mensagem = _conclusao(usuario, ordem, chave_revisao)
        if mensagem:
            return mensagem
    if situacao == "concluida":
        pendente = sum(t["valor"] - t["liquidado"] for t in ordem["titulos"] if t["cancelado_em"] is None)
        with st.form(f"{chave_revisao}:entregar"):
            if pendente > 0:
                st.info(f"Saldo financeiro pendente de {_moeda(pendente)}. A entrega pode ser registrada.")
            confirmado = st.checkbox("Confirmo a entrega do equipamento.")
            entregar = st.form_submit_button("Registrar entrega")
        if entregar:
            os.entregar(usuario, id_, confirmado=confirmado)
            return "Entrega registrada."
    if situacao in os.CANCELAVEIS:
        with st.expander("Cancelar OS"):
            with st.form(f"{chave_revisao}:cancelar"):
                motivo = st.text_area("Justificativa do cancelamento")
                confirmado = st.checkbox("Confirmo o cancelamento da OS.")
                exige_recuperacao = situacao == "concluida" and any(i["produto_id"] is not None for i in ordem["itens"])
                recuperadas = exige_recuperacao and st.checkbox(
                    "Confirmei que as peças foram recuperadas fisicamente e podem voltar ao estoque."
                )
                cancelar = st.form_submit_button("Cancelar OS")
            if cancelar:
                os.cancelar(usuario, id_, situacao, motivo, confirmado=confirmado, pecas_recuperadas=recuperadas)
                st.session_state.pop(f"{chave}:rascunho", None)
                return "OS cancelada."
    return None


def _consultar(usuario, chave, gravar):
    st.subheader("Filtros")
    busca = st.text_input("Pesquisar por ID, cliente, equipamento ou número de série", key=f"{chave}:busca")
    situacao = st.selectbox("Situação", [None, *os.SITUACOES], key=f"{chave}:situacao",
                            format_func=lambda valor: os.SITUACOES.get(valor, "Todas"))
    coluna_inicio, coluna_fim = st.columns(2)
    inicio = coluna_inicio.date_input("Aberta a partir de", value=None, format="DD/MM/YYYY", key=f"{chave}:inicio")
    fim = coluna_fim.date_input("Aberta até", value=None, format="DD/MM/YYYY", key=f"{chave}:fim")
    filtros = (busca, situacao, inicio, fim)
    estado = st.session_state
    if estado.get(f"{chave}:filtros") != filtros:
        estado[f"{chave}:pagina"] = 0
        estado[f"{chave}:filtros"] = filtros
    pagina = estado[f"{chave}:pagina"]
    linhas = os.listar(usuario, busca, situacao=situacao, inicio=inicio, fim=fim, deslocamento=25 * pagina)
    st.subheader("Resultados")
    anterior, status, proxima = st.columns(3)
    anterior.button("Anterior", disabled=pagina == 0, key=f"{chave}:anterior",
                    on_click=estado.__setitem__, args=(f"{chave}:pagina", pagina - 1))
    status.write(f"Página {pagina + 1}")
    proxima.button("Próxima", disabled=len(linhas) <= 25, key=f"{chave}:proxima",
                   on_click=estado.__setitem__, args=(f"{chave}:pagina", pagina + 1))
    if not linhas:
        st.info("Nenhuma ordem de serviço encontrada com os filtros atuais.")
        return None
    _tabela([dict(l, situacao=os.SITUACOES[l["situacao"]], numero_serie=l["numero_serie"] or "—")
             for l in linhas[:25]],
            {"id": "OS", "cliente": "Cliente", "equipamento": "Equipamento", "numero_serie": "Série",
             "situacao": "Situação", "aberta_em": "Abertura", "total": "Total"})
    nomes = {l["id"]: f"#{l['id']} · {l['cliente']} · {l['equipamento']}" for l in linhas[:25]}
    id_ = st.selectbox("Consultar detalhes", list(nomes), index=None, format_func=nomes.__getitem__,
                       key=f"{chave}:os", placeholder="Selecione uma ordem de serviço")
    if id_ is None:
        return None
    ordem = os.consultar(usuario, id_)
    _detalhes(ordem, f"{chave}:{id_}", gravar)
    return _operacoes(usuario, ordem, f"{chave}:{id_}") if gravar else None


def mostrar_ordens_servico(usuario):
    st.title("Ordens de serviço")
    if not os.pode(usuario):
        st.error("Seu perfil não tem permissão para consultar ordens de serviço.")
        return
    chave = f"ordens-servico:{usuario.id}"
    gravar = os.pode(usuario, gravar=True)
    secao = "Consultar ordens de serviço"
    if gravar:
        secao = st.radio("Área", [secao, "Nova ordem de serviço"], horizontal=True, key=f"{chave}:area")
    mensagem = st.session_state.pop(f"{chave}:mensagem", None)
    if mensagem:
        st.success(mensagem)
    try:
        mensagem = _nova(usuario, chave) if secao == "Nova ordem de serviço" else _consultar(usuario, chave, gravar)
        if mensagem:
            st.session_state[f"{chave}:mensagem"] = mensagem
            st.rerun()
    except (os.OrdemServicoErro, cadastros.CadastroErro, estoque.EstoqueErro) as erro:
        st.error(str(erro))

"""Cenários: gastos (ou receitas) planejados, como uma viagem, para ver o efeito no balanço futuro."""

from dataclasses import replace
from datetime import date

import streamlit as st

from core.planejamento import (
    PlanejamentoInvalido, adicionar_item, criar_cenario, definir_cenario_ativo, duplicar_cenario,
    excluir_cenario, remover_item,
)
from core.previsao import primeiro_mes_negativo, projetar
from ui import brl, brl_md, cenarios_vistos, previsao_dados, sessao

st.set_page_config(page_title="Cenários", page_icon="🧳", layout="centered")
st.title("Cenários")
st.caption(
    "Um cenário agrupa gastos que você está pensando em fazer (uma viagem com passagem, hotel e passeios, por "
    "exemplo). Ligue ou desligue cada um e veja no **Balanço futuro** como o saldo muda."
)

HOJE_MES = date.today().replace(day=1)


def gravar(acao, ok: str):
    try:
        with sessao() as s:
            acao(s)
    except PlanejamentoInvalido as e:
        st.error(str(e))
    else:
        st.toast(ok)
        st.rerun()


carregado = previsao_dados()
if carregado is None:
    st.info("Importe um extrato da conta para ver o impacto dos cenários (ele define o saldo de partida).")
    st.stop()
dados, par = carregado
base = projetar(replace(dados, cenarios=[]), par)

with st.form("novo-cenario", clear_on_submit=True):
    nome = st.text_input("Novo cenário", placeholder="ex.: Viagem de julho")
    if st.form_submit_button("Criar", type="primary"):
        gravar(lambda s: criar_cenario(s, nome), "Cenário criado")

cenarios = cenarios_vistos()
if not cenarios:
    st.info("Nenhum cenário ainda. Crie o primeiro acima e adicione os itens.")
    st.stop()

for c in cenarios:
    cid = c["id"]
    total_gasto = sum(i["valor"] for i in c["itens"] if i["tipo"] == "gasto")
    total_receita = sum(i["valor"] for i in c["itens"] if i["tipo"] == "receita")
    with st.expander(f"{'🟢' if c['ativo'] else '⚪'} {c['nome']} · {brl_md(total_gasto)}", expanded=len(cenarios) == 1):
        ligado = st.toggle("Considerar no balanço", value=c["ativo"], key=f"on-{cid}")
        if ligado != c["ativo"]:
            gravar(lambda s: definir_cenario_ativo(s, cid, ligado), "Atualizado")

        if c["itens"]:
            st.dataframe(
                [
                    {
                        "Item": i["descricao"],
                        "Tipo": "Gasto" if i["tipo"] == "gasto" else "Receita extra",
                        "Valor total": brl(i["valor"]),
                        "Mês": f"{i['mes']:%m/%Y}",
                        "Pagamento": "À vista na conta" if i["pagamento"] == "conta"
                        else f"Cartão em {i['parcelas']}x de {brl(i['valor'] / i['parcelas'])}",
                    }
                    for i in c["itens"]
                ],
                hide_index=True, width="stretch",
            )
            # impacto isolado deste cenário (sem os outros)
            so_este = projetar(replace(dados, cenarios=[x for x in dados.cenarios if x.cenario == c["nome"]]), par)
            dfim = so_este.resumo["saldo"].iloc[-1] - base.resumo["saldo"].iloc[-1]
            dmin = so_este.resumo["saldo"].min() - base.resumo["saldo"].min()
            a, b = st.columns(2)
            a.metric(f"Saldo em {par.horizonte} meses", brl(so_este.resumo["saldo"].iloc[-1]), delta=brl(dfim))
            b.metric("Menor saldo", brl(so_este.resumo["saldo"].min()), delta=brl(dmin))
            quando = primeiro_mes_negativo(so_este.resumo, par.reserva_minima)
            if quando and not primeiro_mes_negativo(base.resumo, par.reserva_minima):
                st.error(f"Com este cenário o saldo fica {'abaixo do mínimo' if par.reserva_minima else 'negativo'} a partir de {quando:%m/%Y}.")
            elif quando:
                st.warning(f"O saldo já ficaria {'abaixo do mínimo' if par.reserva_minima else 'negativo'} em {quando:%m/%Y} mesmo sem este cenário.")
            st.caption(
                f"Gastos: {brl_md(total_gasto)}" + (f" · receitas extras: {brl_md(total_receita)}" if total_receita else "")
                + f" · efeito medido sobre os {par.horizonte} meses do horizonte configurado."
            )
        else:
            st.caption("Sem itens ainda.")

        with st.form(f"item-{cid}", clear_on_submit=True):
            st.markdown("**Adicionar item**")
            desc = st.text_input("Descrição", placeholder="ex.: Passagens aéreas", key=f"d-{cid}")
            a, b = st.columns(2)
            tipo = a.radio("Tipo", ["gasto", "receita"], horizontal=True, key=f"t-{cid}",
                           format_func=lambda x: "Gasto" if x == "gasto" else "Receita extra")
            valor = b.number_input("Valor total (R$)", min_value=0.0, step=100.0, format="%.2f", key=f"v-{cid}")
            mes = st.date_input("Mês do gasto (ou da 1ª parcela, se no cartão)", value=HOJE_MES, format="DD/MM/YYYY", key=f"m-{cid}")
            a, b = st.columns(2)
            pag = a.radio("Pagamento", ["conta", "cartao"], horizontal=True, key=f"p-{cid}",
                          format_func=lambda x: "À vista na conta" if x == "conta" else "No cartão")
            parc = b.number_input("Parcelas (só no cartão)", min_value=1, max_value=60, value=1, key=f"n-{cid}")
            st.caption("No cartão, as parcelas caem nas faturas dos meses seguintes, a partir do mês informado.")
            if st.form_submit_button("Adicionar"):
                gravar(lambda s: adicionar_item(s, cid, desc, valor, mes, tipo, pag, int(parc)), "Item adicionado")

        if c["itens"]:
            rem = st.selectbox("Remover item", [None] + [i["id"] for i in c["itens"]], key=f"rm-{cid}",
                               format_func=lambda i: "—" if i is None else next(x["descricao"] for x in c["itens"] if x["id"] == i))
            if rem is not None and st.button("Remover", key=f"rmb-{cid}"):
                gravar(lambda s: remover_item(s, rem), "Item removido")

        with st.popover("Duplicar ou excluir"):
            novo_nome = st.text_input("Nome da cópia", key=f"cn-{cid}", placeholder=f"{c['nome']} (cópia)")
            deslocar = st.number_input("Deslocar os meses em (±)", value=0, step=1, key=f"ds-{cid}",
                                       help="Ex.: +12 copia a viagem para o ano seguinte.")
            if st.button("Duplicar", key=f"dup-{cid}", disabled=not novo_nome.strip()):
                gravar(lambda s: duplicar_cenario(s, cid, novo_nome, int(deslocar)), "Cenário duplicado")
            st.divider()
            if st.button("Excluir este cenário", key=f"del-{cid}", type="secondary"):
                gravar(lambda s: excluir_cenario(s, cid), "Cenário excluído")

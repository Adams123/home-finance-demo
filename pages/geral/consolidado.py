"""Gastos consolidados: fatura do cartão e saídas da conta corrente, juntos, por categoria."""

import pandas as pd
import streamlit as st

from core.consolidado import (
    ORIGENS, gastos_consolidados, lancamentos_da_categoria, meses_do_intervalo, no_intervalo, por_categoria, por_mes,
)
from graficos import fig_gasto_mensal, fig_gastos_origem, tema
from ui import brl, brl_md, lancamentos_conta_df, lancamentos_df

st.set_page_config(page_title="Gastos consolidados", page_icon="🧭", layout="centered")
st.title("Gastos consolidados")
st.caption("Cartão e conta corrente juntos, por categoria. As categorias de mesmo nome se somam.")

try:
    escuro = st.context.theme.type == "dark"
except Exception:
    escuro = False
t = tema(escuro)
GRAFICO = dict(config={"displayModeBar": False}, width="stretch")

g = gastos_consolidados(lancamentos_df(), lancamentos_conta_df())
if g.empty:
    st.info("Importe uma fatura ou um extrato para começar.")
    st.stop()

meses = sorted(g["mes"].unique())
ultimo = meses[-1]
padrao = (meses[max(len(meses) - 6, 0)], ultimo)
if len(meses) > 1:
    de, ate = st.select_slider("Meses", meses, value=padrao, format_func=lambda m: f"{m:%m/%Y}", key="cons-meses")
else:
    de = ate = meses[0]
origens = st.multiselect("De onde", ORIGENS, default=list(ORIGENS), key="cons-origens")
detalhar = st.toggle("Separar subcategorias", key="cons-sub", help="Desligado: agrupa pela categoria principal.")
coluna = "categoria" if detalhar else "categoria_pai"

n = len(meses_do_intervalo(de, ate))
recorte = no_intervalo(g, de, ate, origens or ORIGENS)
if recorte.empty:
    st.info("Sem gastos neste período.")
    st.stop()
cat = por_categoria(recorte, n, coluna)
mensal = por_mes(recorte, de, ate)

total = recorte["valor"].sum()
m1, m2 = st.columns(2)
m1.metric("Total no período", brl(total), help=f"{n} meses")
m2.metric("Média por mês", brl(total / n))
partes = recorte.groupby("origem")["valor"].sum()
if len(partes) > 1:
    st.caption(" · ".join(f"{o}: {brl_md(partes.get(o, 0))}" for o in ORIGENS if o in partes))

st.subheader("Por categoria")
st.plotly_chart(fig_gastos_origem(cat, t), key="cons-cat", **GRAFICO)
if n > 1:
    st.subheader("Mês a mês")
    st.plotly_chart(fig_gasto_mensal(mensal, t), key="cons-mes", **GRAFICO)

st.dataframe(
    cat.rename(columns={"categoria": "Categoria", "total": "Total", "media": "Média por mês", "pct": "% do total"}),
    hide_index=True, width="stretch",
    column_config={
        **{c: st.column_config.NumberColumn(c, format="R$ %.2f") for c in (*ORIGENS, "Total", "Média por mês")},
        "% do total": st.column_config.NumberColumn(format="percent"),
    },
)
st.caption(
    "Fora da conta: o pagamento da fatura (as compras já estão no cartão) e as transferências entre suas "
    "contas. A fatura conta no mês da fatura; a conta, no mês do lançamento. Mês sem gasto entra como zero na média."
)

st.subheader("Lançamentos")
escolhida = st.selectbox("Categoria", list(cat["categoria"]), index=None, placeholder="Escolha uma categoria", key="cons-detalhe")
if escolhida:
    det = lancamentos_da_categoria(recorte, escolhida, coluna)
    st.caption(f"{len(det)} lançamentos · {brl_md(det['valor'].sum())}")
    st.dataframe(
        det[["data", "origem", "descricao", "valor", "detalhe", "categoria"]], hide_index=True, width="stretch",
        column_config={
            "data": st.column_config.DateColumn("Data", format="DD/MM/YY"), "origem": "Origem", "descricao": "Descrição",
            "valor": st.column_config.NumberColumn("Valor", format="R$ %.2f"), "detalhe": "Pessoa / banco",
            "categoria": "Categoria",
        },
    )

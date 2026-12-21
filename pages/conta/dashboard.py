"""Dashboard da conta corrente (regime de caixa). Layout em coluna única para funcionar no celular.

O mês é o da data do lançamento. Pagamento da fatura do cartão e transferências entre contas suas
ficam fora de entradas/saídas (aparecem à parte), para não contar duas vezes o que o módulo do
cartão já detalha.
"""

import streamlit as st

from core.consultas_conta import (
    DIA_SALARIO_ADIANTADO,
    composicao,
    salarios_no_mes_seguinte,
    evolucao_mensal,
    filtrar,
    maiores_saidas,
    mes_parcial,
    opcoes_filtro,
    por_categoria,
    por_meio,
    resumo,
)
from graficos import fig_categorias, fig_entradas_saidas, fig_saldo, rotulo_mes, tema
from paginas.por_categoria import secao_por_categoria
from ui import agendamentos_conta, brl, brl_md, lancamentos_conta_df, saldo_diario_conta, ultimo_dia_do_extrato

st.set_page_config(page_title="Dashboard da conta", page_icon="📊", layout="centered")
st.title("Dashboard da conta")

try:
    escuro = st.context.theme.type == "dark"
except Exception:
    escuro = False
t = tema(escuro)
GRAFICO = dict(config={"displayModeBar": False}, width="stretch")

df = lancamentos_conta_df()
if df.empty:
    st.info("Nenhum extrato importado ainda. Comece por **Importar Extrato**.")
    st.stop()

adiantar = st.toggle(
    "Salário do fim do mês conta no mês seguinte", key="cflt-salario",
    help=f"Salário recebido do dia {DIA_SALARIO_ADIANTADO} em diante passa a contar no mês seguinte, "
    "que é quando ele é usado. Só muda este dashboard; o saldo da conta continua pela data real.",
)
mes_atual = df["mes"].max()  # o padrão é o último mês com movimento, não um que só tenha salário adiantado
if adiantar:
    df = salarios_no_mes_seguinte(df)
op = opcoes_filtro(df)
if st.session_state.get("conta-mes") not in op["meses"]:
    st.session_state["conta-mes"] = mes_atual if mes_atual in op["meses"] else op["meses"][0]
mes = st.selectbox("Mês", op["meses"], format_func=lambda d: f"{d:%m/%Y}", key="conta-mes")
tem_filtro = any(st.session_state.get(k) for k in ("cflt-cat", "cflt-meio"))
with st.expander("Mais filtros", expanded=tem_filtro):  # aberto enquanto houver filtro ativo
    cats = st.multiselect("Categoria", op["categorias"], placeholder="Todas", key="cflt-cat")
    meios = st.multiselect("Meio (Pix, débito, boleto...)", op["meios"], placeholder="Todos", key="cflt-meio")
if cats or meios:
    ativos = [f"{n}: {', '.join(v)}" for n, v in (("Categoria", cats), ("Meio", meios)) if v]
    st.caption("🔎 Filtros ativos · " + " · ".join(ativos))

ultimo = ultimo_dia_do_extrato()
if ultimo and mes_parcial(mes, ultimo):
    st.warning(f"Mês incompleto: há conta com extrato só até {ultimo:%d/%m/%Y}. Os totais ainda vão mudar.")

df_mes = filtrar(df, mes=mes, categorias=cats, meios=meios)
if df_mes.empty:
    st.warning("Nenhum lançamento com esses filtros.")
    st.stop()
r = resumo(df_mes)

c1, c2 = st.columns(2)
c1.metric("Entradas", brl(r.entradas), help="Salário, Pix recebidos e rendimentos")
c2.metric("Saídas", brl(r.saidas), help="Pix, débito, boletos e débitos automáticos. Sem a fatura do cartão.")
st.metric("Resultado do mês", brl(r.resultado), help="Entradas − saídas")
for lado, rotulo in (("entrada", "entradas"), ("saida", "saídas")):
    with st.expander(f"O que está nas {rotulo}"):
        itens = composicao(df_mes, lado)
        if itens.empty:
            st.caption(f"Sem {rotulo} neste filtro.")
            continue
        st.caption(f"{len(itens)} lançamentos · {brl_md(abs(itens['valor'].sum()))}")
        st.dataframe(
            itens.assign(valor=itens["valor"].abs())[["data", "banco", "descricao", "categoria", "valor"]],
            hide_index=True,
            width="stretch",
            column_config={
                "data": st.column_config.DateColumn("Data", format="DD/MM/YY"),
                "banco": "Banco",
                "descricao": "Descrição",
                "categoria": "Categoria",
                "valor": st.column_config.NumberColumn("Valor", format="R$ %.2f"),
            },
        )
if r.pago_fatura:
    st.caption(
        f"Pago da fatura do cartão neste mês: {brl_md(r.pago_fatura)} (fora das saídas; o detalhe está em "
        "Gerenciamento de Cartão)."
    )
if r.transferencias:
    st.caption(f"Transferências entre suas contas: {brl_md(r.transferencias)} (fora de entradas e saídas).")

agendados = agendamentos_conta()
if agendados:
    st.subheader("Próximas saídas agendadas")
    st.caption(
        "Débitos já programados que aparecem no fim do extrato (fatura do cartão, débito automático, "
        "boletos). Independem do mês escolhido acima."
    )
    st.dataframe(
        [{"Data": a.data, "Descrição": a.descricao, "Valor": brl(abs(a.valor))} for a in agendados],
        hide_index=True,
        width="stretch",
        column_config={"Data": st.column_config.DateColumn(format="DD/MM/YY")},
    )
    st.metric("Total agendado", brl(-sum(a.valor for a in agendados)))

st.subheader("Saídas por categoria")
g = por_categoria(df_mes, "saida")
if g.empty:
    st.caption("Sem saídas neste filtro.")
else:
    if (g["categoria"] == "Sem categoria").any():
        st.caption("Há saídas sem categoria: classifique em **Classificar** ou crie regras.")
    st.plotly_chart(fig_categorias(g, t, base="das saídas"), key="c-cat", **GRAFICO)

st.subheader("Entradas por categoria")
ge = por_categoria(df_mes, "entrada")
if ge.empty:
    st.caption("Sem entradas neste filtro.")
else:
    st.plotly_chart(fig_categorias(ge, t, base="das entradas"), key="c-ent", **GRAFICO)

st.subheader("Saídas por meio")
gm = por_meio(df_mes)
if not gm.empty:
    st.plotly_chart(fig_categorias(gm, t, base="das saídas"), key="c-meio", **GRAFICO)

st.subheader("Maiores saídas")
top = maiores_saidas(df_mes)
st.dataframe(
    [{"Data": l.data, "Descrição": l.descricao, "Valor": brl(l.valor_abs), "Categoria": l.categoria} for l in top.itertuples()],
    hide_index=True, width="stretch", column_config={"Data": st.column_config.DateColumn(format="DD/MM")},
)

# Evolução e saldo olham o histórico todo (só os filtros de categoria e meio valem).
st.subheader("Entradas × saídas por mês")
ev = evolucao_mensal(filtrar(df, categorias=cats, meios=meios))
if len(ev) >= 1:
    st.plotly_chart(fig_entradas_saidas(ev, t), key="c-evol", **GRAFICO)
    if len(ev) == 1:
        st.caption(f"Só há dados de {rotulo_mes(ev['mes'].iloc[0])}; a evolução aparece com mais meses.")

sd = saldo_diario_conta()
if not sd.empty:
    st.subheader("Saldo da conta")
    st.metric("Saldo mais recente", brl(sd["saldo"].iloc[-1]), help=f"Ao fim de {sd['data'].iloc[-1]:%d/%m/%Y}")
    st.plotly_chart(fig_saldo(sd, t), key="c-saldo", **GRAFICO)

secao_por_categoria(filtrar(df, categorias=cats, meios=meios), mes, "conta")

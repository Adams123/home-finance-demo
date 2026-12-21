"""Seção "Lançamentos por categoria", usada nos dashboards da fatura e do extrato. Só consulta."""

import pandas as pd
import streamlit as st

from core.consultas import lancamentos_das_categorias, medias_por_categoria, serie_por_categoria
from ui import brl, brl_md


@st.fragment
def secao_por_categoria(df, mes, escopo: str = "cartao"):
    """`df`: lançamentos já com os filtros da página (menos o de mês); `mes`: o escolhido no topo."""
    conta = escopo == "conta"
    col_mes, col_data = ("mes", "data") if conta else ("mes_fatura", "data_compra")
    st.subheader("Lançamentos por categoria")
    opcoes = sorted(set(df["categoria"]) | set(df["categoria_pai"]))
    chave = f"porcat-{escopo}"
    if any(c not in opcoes for c in st.session_state.get(chave, [])):  # um filtro tirou uma categoria escolhida
        st.session_state[chave] = [c for c in st.session_state[chave] if c in opcoes]
    escolhidas = st.multiselect(
        "Categorias", opcoes, placeholder="Escolha uma ou mais categorias", key=chave,
        help="Escolher uma categoria pai inclui as subcategorias.",
    )
    meses = sorted(df[col_mes].unique())
    if not meses:
        return
    padrao = (mes, mes) if mes in meses else (meses[-1], meses[-1])
    chave_meses = f"{chave}-meses"
    if st.session_state.get(chave_meses) and not set(st.session_state[chave_meses]) <= set(meses):
        st.session_state.pop(chave_meses)
    if len(meses) > 1:
        de, ate = st.select_slider(
            "Meses", meses, value=padrao, format_func=lambda m: f"{m:%m/%Y}", key=chave_meses,
            help="Arraste as pontas para escolher o intervalo. Mês sem lançamento da categoria conta como zero na média.",
        )
    else:
        de = ate = meses[0]
    if not escolhidas:
        return

    det = lancamentos_das_categorias(df, escolhidas, col_mes, col_data, de, ate)
    if det.empty:
        st.info("Nenhum lançamento dessas categorias neste período.")
        return
    serie = serie_por_categoria(df, escolhidas, col_mes, de, ate)
    resumo = medias_por_categoria(serie)
    n = serie["mes"].nunique()
    total = resumo[resumo["categoria"] == resumo["categoria"].iloc[-1]].iloc[0]  # "Total" ou a única categoria
    periodo = f"{de:%m/%Y}" if de == ate else f"{de:%m/%Y} a {ate:%m/%Y}"

    m1, m2 = st.columns(2)
    if conta:  # entradas e saídas separadas: numa transferência o líquido é zero e não diz nada
        m1.metric(f"Saídas ({periodo})", brl(total["saidas_total"]), help=f"{n} meses")
        m2.metric("Média de saídas por mês", brl(total["saidas_media"]))
        m1.metric("Entradas no período", brl(total["entradas_total"]))
        m2.metric("Média de entradas por mês", brl(total["entradas_media"]))
    else:
        m1.metric(f"Total ({periodo})", brl(total["liquido_total"]), help=f"{n} meses")
        m2.metric("Média por mês", brl(total["liquido_media"]))

    # gráfico e tabela, mês a mês
    if conta:
        t = serie[serie["categoria"] == serie["categoria"].iloc[-1]]
        mensal = pd.DataFrame({"Mês": pd.to_datetime(t["mes"]), "Entradas": t["entradas"], "Saídas": t["saidas"]})
        st.bar_chart(mensal, x="Mês", y=["Entradas", "Saídas"], stack=False)
        tabela = mensal.assign(Mês=mensal["Mês"].dt.strftime("%m/%Y"))
    else:
        larga = serie.pivot(index="mes", columns="categoria", values="liquido")[list(dict.fromkeys(serie["categoria"]))]
        larga.insert(0, "Mês", pd.to_datetime(larga.index))
        st.bar_chart(larga.drop(columns="Total", errors="ignore"), x="Mês", stack=True)
        tabela = larga.assign(Mês=larga["Mês"].dt.strftime("%m/%Y")).reset_index(drop=True)
    colunas = {c: st.column_config.NumberColumn(c, format="R$ %.2f") for c in tabela.columns if c != "Mês"}
    with st.expander(f"Mês a mês ({n})"):
        st.dataframe(tabela, hide_index=True, width="stretch", column_config=colunas)

    if len(escolhidas) > 1:
        if conta:
            medias = resumo.rename(columns={
                "categoria": "Categoria", "saidas_total": "Saídas", "saidas_media": "Média de saídas",
                "entradas_total": "Entradas", "entradas_media": "Média de entradas",
            })[["Categoria", "Saídas", "Média de saídas", "Entradas", "Média de entradas"]]
        else:
            medias = resumo.rename(columns={"categoria": "Categoria", "liquido_total": "Total", "liquido_media": "Média por mês"})[
                ["Categoria", "Total", "Média por mês"]]
        st.dataframe(
            medias, hide_index=True, width="stretch",
            column_config={c: st.column_config.NumberColumn(c, format="R$ %.2f") for c in medias.columns if c != "Categoria"},
        )
        st.caption("O total não repete lançamentos quando uma categoria escolhida é pai de outra.")

    st.markdown(f"**Lançamentos** · {len(det)}")
    if conta:
        v = det["valor"]
        st.caption(f"entradas {brl_md(v[v > 0].sum())} · saídas {brl_md(abs(v[v < 0].sum()))}")
    extras = ["banco"] if conta else ["parcela", "pessoa"]
    if not conta:
        det = det.assign(
            parcela=[
                f"{int(a)}/{int(t)}" if t == t and t is not None else ""  # t != t: NaN
                for a, t in zip(det["parcela_atual"], det["parcela_total"])
            ]
        )
    st.dataframe(
        det[[col_data, "descricao", "valor", *extras, "categoria"]],
        hide_index=True,
        width="stretch",
        column_config={
            col_data: st.column_config.DateColumn("Data", format="DD/MM/YY"),
            "descricao": "Descrição",
            "valor": st.column_config.NumberColumn("Valor", format="R$ %.2f"),
            "banco": "Banco",
            "parcela": "Parcela",
            "pessoa": "Pessoa",
            "categoria": "Categoria",
        },
    )

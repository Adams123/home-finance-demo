"""Classificação manual dos lançamentos de uma fatura (cartão) ou de um mês (conta)."""

import pandas as pd
import streamlit as st

from core.categorias import classificar_manual, sugerir_padrao
from core.regras import RegraInvalida, aplicar_regras, criar_regra
from ui import brl_md, categorias_ativas, categorias_vistas, lancamentos_conta_df, lancamentos_df, sessao

from core.escopo import por_nome as escopo_por_nome


def render(escopo: str = "cartao"):
    ESC = escopo_por_nome(escopo)

    SEM = "Sem categoria"


    def mostrar_sugestoes():
        """Fora do bloco do botão Salvar, para sobreviver ao rerun do clique em 'Criar regra'."""
        sugestoes = st.session_state.get(f"sugestoes-{escopo}", [])
        if sugestoes:
            st.subheader("Criar regra a partir do que você classificou?")
            st.caption("Ajuste o padrão se quiser. A regra vale para o que já existe sem categoria e para os próximos lançamentos.")
            cats = {c.nome: c.id for c in categorias_ativas(escopo)}
            ver = st.session_state[f"sugestoes_ver-{escopo}"]
            for i, (padrao, nome_cat) in enumerate(sugestoes):
                c1, c2 = st.columns([3, 1])
                novo = c1.text_input(f"→ {nome_cat}", value=padrao, key=f"sug{ver}-{i}")
                if c2.button("Criar regra", key=f"btn{ver}-{i}"):
                    try:
                        with sessao() as s:
                            criar_regra(s, novo, cats[nome_cat], "contem", escopo=ESC)
                            r = aplicar_regras(s, escopo=ESC)
                    except (RegraInvalida, KeyError) as e:
                        st.error(str(e))
                    else:
                        st.session_state[f"sugestoes-{escopo}"] = [x for j, x in enumerate(sugestoes) if j != i]
                        st.toast(f"Regra criada: {r.classificadas} lançamentos classificados.")
                        st.rerun()


    st.set_page_config(page_title="Classificar", page_icon="🧾", layout="centered")
    st.title("Classificar gastos")

    conta = escopo == "conta"
    col_mes, col_data = ("mes", "data") if conta else ("mes_fatura", "data_compra")
    todos = lancamentos_conta_df() if conta else lancamentos_df()  # em cache; qualquer gravação o invalida
    if conta:  # pagamento da fatura e transferências não são gasto nem receita: não se classificam
        todos = todos[~todos["tipo"].isin(ESC.tipos_fora)]
    if todos.empty:
        st.info("Nenhum extrato importado ainda." if conta else "Nenhuma fatura importada ainda. Comece pela página inicial.")
        st.stop()

    meses = sorted(todos[col_mes].unique(), reverse=True)
    mes = st.selectbox("Mês" if conta else "Fatura", meses, format_func=lambda d: f"{d:%m/%Y}")
    so_sem = st.toggle("Mostrar só sem categoria", value=True)

    categorias = categorias_ativas(escopo)
    if not categorias:
        st.warning("Crie categorias na página **Categorias** antes de classificar.")
        st.stop()
    por_nome = {c.nome: c.id for c in categorias}

    linhas = todos[todos[col_mes] == mes]
    if so_sem:
        linhas = linhas[linhas["categoria_id"].isna()]
    linhas = linhas.sort_values([col_data, "id"], ascending=[False, True])
    if linhas.empty:
        st.success("Nada para classificar neste filtro. 🎉")
        mostrar_sugestoes()
        st.stop()

    df = pd.DataFrame(
        {
            "id": int(t.id),
            "Data": getattr(t, col_data),
            "Descrição": t.descricao,
            "Valor": t.valor,
            **({"Banco": t.banco} if conta else {}),
            **({} if conta else {"Parcela": f"{int(t.parcela_atual)}/{int(t.parcela_total)}" if pd.notna(t.parcela_total) else ""}),
            "Categoria": t.categoria,
        }
        for t in linhas.itertuples()
    )
    st.caption(f"{len(df)} lançamentos · {brl_md(df['Valor'].sum())}")

    editado = st.data_editor(
        df,
        hide_index=True,
        width="stretch",
        disabled=["id", "Data", "Descrição", "Valor", "Banco", "Parcela"],  # colunas ausentes são ignoradas
        column_config={
            "id": None,  # coluna escondida
            "Data": st.column_config.DateColumn(format="DD/MM"),
            "Valor": st.column_config.NumberColumn(format="R$ %.2f"),
            "Categoria": st.column_config.SelectboxColumn(options=[SEM, *por_nome], required=True),
        },
        key=f"editor-{mes}-{so_sem}",
    )

    mudou = editado[editado["Categoria"] != df["Categoria"]]
    if st.button(f"Salvar ({len(mudou)} alterações)", type="primary", disabled=mudou.empty):
        with sessao() as s:
            for nome, grupo in mudou.groupby("Categoria"):
                classificar_manual(s, grupo["id"].tolist(), por_nome.get(nome), escopo=ESC)
        st.success("Classificação salva.")
        descr = dict(zip(linhas["id"], linhas["descricao_normalizada"]))
        sugestoes, vistos = [], set()
        for _, linha in mudou[mudou["Categoria"] != SEM].iterrows():
            padrao = sugerir_padrao(descr[linha["id"]])
            if (padrao, linha["Categoria"]) not in vistos:
                vistos.add((padrao, linha["Categoria"]))
                sugestoes.append((padrao, linha["Categoria"]))
        st.session_state[f"sugestoes-{escopo}"] = sugestoes
        st.session_state[f"sugestoes_ver-{escopo}"] = st.session_state.get(f"sugestoes_ver-{escopo}", 0) + 1


    mostrar_sugestoes()

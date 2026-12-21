"""Receitas esperadas: salários base (todo mês) e valores avulsos (férias, plantão, 13º...)."""

from datetime import date

import streamlit as st

from core import titulares

from core.planejamento import (
    PlanejamentoInvalido, criar_receita, editar_receita, excluir_receita,
)
from ui import brl, lancamentos_conta_df, receitas_vistas, sessao

st.set_page_config(page_title="Receitas esperadas", page_icon="💰", layout="centered")
st.title("Receitas esperadas")
st.caption(
    "O que você espera receber nos próximos meses. Informe o **salário base** de cada pessoa (vale todo "
    "mês, a partir da data que você indicar) e, à parte, os valores **avulsos** de um mês só: 1/3 de "
    "férias, plantão, 13º. Eles não se repetem."
)

HOJE_MES = date.today().replace(day=1)


def executar(acao, ok: str):
    """Roda `acao(sessao)` numa sessão própria e mostra o erro de validação, se houver."""
    try:
        with sessao() as s:
            acao(s)
    except PlanejamentoInvalido as e:
        st.error(str(e))
    else:
        st.toast(ok)
        st.rerun()


def mes_texto(d) -> str:
    return "—" if d is None else f"{d:%m/%Y}"


receitas = receitas_vistas()
fixas = [r for r in receitas if not r["eventual"]]
avulsas = [r for r in receitas if r["eventual"]]

# ---- salários base --------------------------------------------------------------------------------
st.subheader("Salários base")
if fixas:
    st.dataframe(
        [
            {"Nome": r["nome"], "Valor mensal": brl(r["valor"]), "A partir de": mes_texto(r["mes_inicio"]),
             "Até": mes_texto(r["mes_fim"]) if r["mes_fim"] else "sem fim", "Ativa": "sim" if r["ativa"] else "não"}
            for r in fixas
        ],
        hide_index=True, width="stretch",
    )
    st.metric("Total mensal (ativos)", brl(sum(r["valor"] for r in fixas if r["ativa"])))
else:
    st.info("Nenhum salário informado ainda. Adicione o seu e o da sua esposa abaixo.")

with st.form("nova-fixa", clear_on_submit=True):
    st.markdown("**Novo salário base**")
    nome = st.text_input("Nome", placeholder=f"ex.: Salário {titulares.nome_exibicao(0)}")
    c1, c2 = st.columns(2)
    valor = c1.number_input("Valor mensal (R$)", min_value=0.0, step=100.0, format="%.2f")
    inicio = c2.date_input("A partir de", value=HOJE_MES, format="DD/MM/YYYY", help="Vale o mês inteiro dessa data.")
    tem_fim = st.checkbox("Tem data final (ex.: contrato termina)")
    fim = st.date_input("Até", value=HOJE_MES, format="DD/MM/YYYY", disabled=not tem_fim)
    st.caption("Um reajuste vira uma segunda linha: encerre a antiga e crie a nova a partir do mês do aumento.")
    if st.form_submit_button("Adicionar", type="primary"):
        executar(lambda s: criar_receita(s, nome, valor, inicio, fim if tem_fim else None), "Salário adicionado")

# ---- avulsas --------------------------------------------------------------------------------------
st.subheader("Valores avulsos (um mês só)")
if avulsas:
    st.dataframe(
        [
            {"Nome": r["nome"], "Valor": brl(r["valor"]), "Mês": mes_texto(r["mes_inicio"]), "Ativa": "sim" if r["ativa"] else "não"}
            for r in avulsas
        ],
        hide_index=True, width="stretch",
    )
else:
    st.caption("Nenhum valor avulso.")

if fixas:
    with st.form("terco", clear_on_submit=True):
        st.markdown("**1/3 de férias**")
        st.caption("Calcula um terço do salário base escolhido e lança no mês das férias.")
        base = st.selectbox("Salário base", [r["id"] for r in fixas], format_func=lambda i: next(
            f"{r['nome']} ({brl(r['valor'])})" for r in fixas if r["id"] == i))
        mes_ferias = st.date_input("Mês do recebimento", value=HOJE_MES, format="DD/MM/YYYY")
        if st.form_submit_button("Adicionar 1/3 de férias"):
            r = next(x for x in fixas if x["id"] == base)
            executar(lambda s: criar_receita(s, f"1/3 de férias: {r['nome']}", r["valor"] / 3, mes_ferias, eventual=True),
                     "1/3 de férias adicionado")

with st.form("nova-avulsa", clear_on_submit=True):
    st.markdown("**Outro valor avulso** (plantão, 13º, bônus...)")
    nome_a = st.text_input("Descrição", placeholder="ex.: Plantão de dezembro (com feriado)")
    c1, c2 = st.columns(2)
    valor_a = c1.number_input("Valor (R$)", min_value=0.0, step=100.0, format="%.2f")
    mes_a = c2.date_input("Mês do recebimento", value=HOJE_MES, format="DD/MM/YYYY")
    if st.form_submit_button("Adicionar"):
        executar(lambda s: criar_receita(s, nome_a, valor_a, mes_a, eventual=True), "Valor avulso adicionado")

# ---- editar / excluir -----------------------------------------------------------------------------
if receitas:
    st.subheader("Editar ou excluir")
    alvo = st.selectbox(
        "Receita", [r["id"] for r in receitas],
        format_func=lambda i: next(
            f"{r['nome']} · {brl(r['valor'])} · {mes_texto(r['mes_inicio'])}" + (" (avulsa)" if r["eventual"] else "")
            for r in receitas if r["id"] == i),
    )
    r = next(x for x in receitas if x["id"] == alvo)
    novo_valor = st.number_input("Valor (R$)", min_value=0.0, value=float(r["valor"]), step=100.0, format="%.2f", key=f"ev{alvo}")
    tem_fim_e = False
    novo_fim = None
    if not r["eventual"]:
        tem_fim_e = st.checkbox("Tem data final", value=r["mes_fim"] is not None, key=f"tf{alvo}")
        novo_fim = st.date_input("Até", value=r["mes_fim"] or HOJE_MES, format="DD/MM/YYYY", disabled=not tem_fim_e, key=f"fe{alvo}")
    b1, b2, b3 = st.columns(3)
    if b1.button("Salvar"):
        executar(lambda s: editar_receita(s, alvo, valor=novo_valor, mes_fim=novo_fim if tem_fim_e else None), "Atualizada")
    if b2.button("Reativar" if not r["ativa"] else "Desativar"):
        executar(lambda s: editar_receita(s, alvo, ativa=not r["ativa"]), "Atualizada")
    if b3.button("Excluir", type="secondary"):
        executar(lambda s: excluir_receita(s, alvo), "Excluída")

# ---- o que entrou de fato -------------------------------------------------------------------------
df = lancamentos_conta_df()
if not df.empty:
    with st.expander("O que entrou na conta nos últimos meses (referência)"):
        ent = df[df["tipo"].isin(["entrada", "rendimento"])]
        if ent.empty:
            st.caption("Sem entradas no extrato.")
        else:
            tab = ent.pivot_table(index="mes", columns="categoria_pai", values="valor", aggfunc="sum", fill_value=0.0)
            tab["Total"] = tab.sum(axis=1)
            tab = tab.sort_index(ascending=False)
            tab.index = [f"{m:%m/%Y}" for m in tab.index]
            st.dataframe(tab.map(brl), width="stretch")
            st.caption("Compare com o salário base que você informou: meses com férias ou plantão saem do padrão.")

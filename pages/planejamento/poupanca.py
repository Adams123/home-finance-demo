"""Poupança e reserva de emergência: saldos mês a mês, aportes planejados e projeção."""

from dataclasses import replace
from datetime import date

import pandas as pd
import streamlit as st

from core.planejamento import (
    PlanejamentoInvalido, definir_aporte, editar_saldo, registrar_saldo, salvar_parametros,
)
from core.previsao import projetar, somar_meses
from graficos import fig_poupanca, tema
from ui import aportes_vistos, brl, previsao_dados, saldos_vistos, sessao

st.set_page_config(page_title="Poupança e reserva", page_icon="🏦", layout="centered")
st.title("Poupança e reserva")
st.caption(
    "Registre mês a mês quanto você tem na poupança e na reserva de emergência. A projeção parte do saldo "
    "mais recente, soma os aportes planejados (e o rendimento, se você informar) e mostra quanto terá "
    "daqui a alguns meses."
)

try:
    escuro = st.context.theme.type == "dark"
except Exception:
    escuro = False
t = tema(escuro)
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
    st.info("Importe um extrato da conta para usar a projeção (ele define o mês de partida).")
    st.stop()
dados, par = carregado

# ---- saldos ---------------------------------------------------------------------------------------
saldos = saldos_vistos()
st.subheader("Saldos informados")
c1, c2, c3 = st.columns(3)
c1.metric("Poupança", brl(dados.poupanca_atual))
c2.metric("Reserva de emergência", brl(dados.reserva_atual))
c3.metric("Total", brl(dados.poupanca_atual + dados.reserva_atual))
if not saldos:
    st.info("Nenhum saldo registrado. Informe abaixo os valores de hoje; nos meses seguintes é só acrescentar.")

with st.form("saldo", clear_on_submit=False):
    st.markdown("**Registrar saldo do mês**")
    mes = st.date_input("Mês", value=HOJE_MES, format="DD/MM/YYYY", help="Registrar de novo o mesmo mês substitui o valor.")
    a, b = st.columns(2)
    poup = a.number_input("Poupança (R$)", min_value=0.0, value=None, step=100.0, format="%.2f", placeholder="deixe vazio para manter")
    res = b.number_input("Reserva de emergência (R$)", min_value=0.0, value=None, step=100.0, format="%.2f", placeholder="deixe vazio para manter")
    st.caption("Campo vazio mantém o que já foi salvo nesse mês. Deixar os dois vazios apaga o registro do mês.")
    if st.form_submit_button("Salvar saldo", type="primary"):
        gravar(lambda s: registrar_saldo(s, mes, poup, res), "Saldo registrado")

if saldos:
    st.markdown("**Editar saldos salvos**")
    st.caption("Altere direto na tabela e clique em salvar. Apagar os dois valores de um mês remove o mês.")
    # float: um valor não informado vira célula vazia (NaN), e a coluna continua numérica
    base = pd.DataFrame(saldos).astype({"poupanca": float, "reserva": float}).iloc[::-1].reset_index(drop=True)
    tabela = pd.DataFrame(
        {
            "Mês": base["mes"].map(lambda d: f"{d:%m/%Y}"),
            "Poupança": base["poupanca"],
            "Reserva": base["reserva"],
            "Variação poupança": base["poupanca"].diff(-1),
            "Variação reserva": base["reserva"].diff(-1),
        }
    )
    versao_s = st.session_state.get("saldo-v", 0)
    ed_s = st.data_editor(
        tabela, hide_index=True, width="stretch", key=f"saldos-{versao_s}",
        disabled=["Mês", "Variação poupança", "Variação reserva"],
        column_config={
            **{k: st.column_config.NumberColumn(min_value=0.0, format="R$ %.2f") for k in ("Poupança", "Reserva")},
            **{k: st.column_config.NumberColumn(format="R$ %.2f") for k in ("Variação poupança", "Variação reserva")},
        },
    )
    editados = [
        (base["mes"][i], None if pd.isna(a["Poupança"]) else a["Poupança"], None if pd.isna(a["Reserva"]) else a["Reserva"])
        for i, a in ed_s.iterrows()
        if any(
            not (pd.isna(a[c]) and pd.isna(tabela[c][i]) or a[c] == tabela[c][i]) for c in ("Poupança", "Reserva")
        )
    ]
    if st.button(f"Salvar edições ({len(editados)} meses)", disabled=not editados, key="saldo-editar"):
        def aplicar_saldos(s):
            for m, p, r in editados:
                editar_saldo(s, m, p, r)
        st.session_state["saldo-v"] = versao_s + 1
        gravar(aplicar_saldos, "Saldos atualizados")

# ---- parâmetros -----------------------------------------------------------------------------------
st.subheader("Aportes e rendimento")
with st.form("aportes-padrao"):
    a, b = st.columns(2)
    ap = a.number_input("Aporte mensal na poupança (R$)", min_value=0.0, value=par.aporte_poupanca, step=100.0, format="%.2f")
    ar = b.number_input("Aporte mensal na reserva (R$)", min_value=0.0, value=par.aporte_reserva, step=100.0, format="%.2f")
    a, b = st.columns(2)
    rp = a.number_input("Rendimento da poupança (% ao mês)", min_value=0.0, value=par.rendimento_poupanca, step=0.1, format="%.2f")
    rr = b.number_input("Rendimento da reserva (% ao mês)", min_value=0.0, value=par.rendimento_reserva, step=0.1, format="%.2f")
    desc = st.toggle(
        "Descontar os aportes do saldo da conta", value=par.descontar_aportes,
        help="Ligado: o dinheiro aportado sai do saldo da conta no Balanço futuro. Desligue se os aportes "
        "vêm de outra fonte e não passam por esta conta.",
    )
    reserva_min = st.number_input("Saldo mínimo desejado na conta (R$)", min_value=0.0, value=par.reserva_minima, step=500.0, format="%.2f",
                                  help="O Balanço futuro avisa o primeiro mês em que o saldo da conta ficar abaixo disso.")
    if st.form_submit_button("Salvar", type="primary"):
        gravar(lambda s: salvar_parametros(s, aporte_poupanca=ap, aporte_reserva=ar, rendimento_poupanca=rp,
                                           rendimento_reserva=rr, descontar_aportes=desc, reserva_minima=reserva_min),
               "Parâmetros salvos")

st.markdown("**Aportes de meses específicos** (vazio = usa o aporte mensal acima)")
meses = [somar_meses(dados.primeiro_mes, i) for i in range(12)]
ov = aportes_vistos()
df_ap = pd.DataFrame(
    {"Mês": f"{m:%m/%Y}", "Poupança": (ov.get(m) or (None, None))[0], "Reserva": (ov.get(m) or (None, None))[1]}
    for m in meses
)
versao = st.session_state.get("aporte-v", 0)
ed = st.data_editor(
    df_ap, hide_index=True, width="stretch", disabled=["Mês"], key=f"aportes-{versao}",
    column_config={"Poupança": st.column_config.NumberColumn(min_value=0.0, format="R$ %.2f"),
                   "Reserva": st.column_config.NumberColumn(min_value=0.0, format="R$ %.2f")},
)


def _igual(x, y):
    return (pd.isna(x) and pd.isna(y)) or x == y


alterados = [
    (meses[i], None if pd.isna(a["Poupança"]) else a["Poupança"], None if pd.isna(a["Reserva"]) else a["Reserva"])
    for i, ((_, a), (_, b)) in enumerate(zip(ed.iterrows(), df_ap.iterrows()))
    if not (_igual(a["Poupança"], b["Poupança"]) and _igual(a["Reserva"], b["Reserva"]))
]
if st.button(f"Salvar aportes ({len(alterados)} meses alterados)", disabled=not alterados):
    def aplicar(s):
        for m, p, r in alterados:
            definir_aporte(s, m, p, r)
    st.session_state["aporte-v"] = versao + 1
    gravar(aplicar, "Aportes salvos")

# ---- projeção -------------------------------------------------------------------------------------
st.subheader("Quanto terei daqui a…")
n = st.slider("Meses à frente", 1, 36, 3)
proj = projetar(dados, replace(par, horizonte=n)).poupanca
fim = proj.iloc[-1]
c1, c2, c3 = st.columns(3)
c1.metric(f"Poupança em {n} meses", brl(fim["poupanca"]), delta=brl(fim["poupanca"] - dados.poupanca_atual))
c2.metric("Reserva de emergência", brl(fim["reserva"]), delta=brl(fim["reserva"] - dados.reserva_atual))
c3.metric("Total", brl(fim["total"]), delta=brl(fim["total"] - dados.poupanca_atual - dados.reserva_atual))
st.caption(f"Em {fim['mes']:%m/%Y}, partindo do saldo mais recente informado.")
if n > 1:
    st.plotly_chart(fig_poupanca(proj, t), config={"displayModeBar": False}, width="stretch", key="g-poupanca")
st.dataframe(
    proj.assign(mes=proj["mes"].map(lambda d: f"{d:%m/%Y}")).rename(
        columns={"mes": "Mês", "poupanca": "Poupança", "reserva": "Reserva", "total": "Total"}),
    hide_index=True, width="stretch",
    column_config={k: st.column_config.NumberColumn(format="R$ %.2f") for k in ("Poupança", "Reserva", "Total")},
)

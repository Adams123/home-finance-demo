"""Balanço futuro: previsão mês a mês do saldo da conta, com cenários e poupança. Coluna única."""

from dataclasses import replace
from datetime import date

import pandas as pd
import streamlit as st

from core.planejamento import PlanejamentoInvalido, cobertura, informar_fatura
from core.previsao import GRUPOS_GASTO, backtest, primeiro_mes_negativo, projetar, somar_meses
from graficos import fig_fluxo_previsto, fig_saldo_previsto, rotulo_mes, tema
from ui import brl, brl_md, cenarios_vistos, previsao_dados, sessao

st.set_page_config(page_title="Balanço futuro", page_icon="📈", layout="centered")
st.title("Balanço futuro")

try:
    escuro = st.context.theme.type == "dark"
except Exception:
    escuro = False
t = tema(escuro)
GRAFICO = dict(config={"displayModeBar": False}, width="stretch")

carregado = previsao_dados()
if carregado is None:
    st.info("Importe um extrato da conta (Gerenciamento de Conta) para começar: ele fornece o saldo de partida.")
    st.stop()
dados, par = carregado

# ---- controles ----------------------------------------------------------------------------------------
HORIZONTES = [3, 6, 12, 24]
horizonte = st.selectbox("Olhar para frente", HORIZONTES, index=HORIZONTES.index(par.horizonte) if par.horizonte in HORIZONTES else 2,
                         format_func=lambda n: f"{n} meses")
cenarios = cenarios_vistos()
escolhidos = st.multiselect(
    "Cenários considerados", [c["nome"] for c in cenarios], default=[c["nome"] for c in cenarios if c["ativo"]],
    placeholder="Nenhum", help="Os cenários são criados na página Cenários. Aqui você escolhe quais entram nesta visão.",
)

par_h = replace(par, horizonte=horizonte)
base = projetar(replace(dados, cenarios=[]), par_h)
com = projetar(replace(dados, cenarios=[i for i in dados.cenarios if i.cenario in escolhidos]), par_h) if escolhidos else base
r = com.resumo

# ---- avisos --------------------------------------------------------------------------------------------
hoje_mes = date.today().replace(day=1)
if hoje_mes > dados.primeiro_mes:
    st.warning(
        f"O extrato importado não cobre o mês atual ({hoje_mes:%m/%Y}). "
        "Importe o extrato atualizado para a previsão partir do saldo certo."
    )
if not dados.receitas:
    st.warning("Nenhuma receita informada: a previsão só mostra gastos. Cadastre seus salários em **Receitas esperadas**.")
if not dados.premissas:
    st.info("Nenhuma categoria foi escolhida em **Premissas de gastos**: só entram as parcelas e a fatura do cartão.")
sem_cat = [(o, cobertura(dados, par, o).sem_categoria) for o in ("conta", "cartao")]
if any(v for _, v in sem_cat):
    st.warning(
        "Há gastos sem categoria no histórico (" + ", ".join(f"{'conta' if o == 'conta' else 'cartão'}: {brl_md(v)}" for o, v in sem_cat if v)
        + "). Eles ficam fora das médias; classifique para a previsão ficar completa."
    )

# ---- fatura em aberto ----------------------------------------------------------------------------------
abertas = [m for m in (somar_meses(dados.primeiro_mes, i) for i in range(6)) if m not in dados.faturas_conhecidas]
informadas = {m: v for m, v in dados.faturas_informadas.items() if m not in dados.faturas_conhecidas}
with st.expander("Fatura em aberto" + "".join(f" · {m:%m/%Y}: {brl_md(v)}" for m, v in sorted(informadas.items()))):
    st.caption(
        "Informe o total atual da fatura que ainda não fechou (mês do **vencimento**). Ele substitui a "
        "estimativa daquele mês, parcelas inclusive. Atualize quando quiser; ao importar a fatura fechada, "
        "vale o total dela."
    )
    if abertas:
        mes_ab = st.selectbox("Vencimento em", abertas, format_func=lambda m: f"{m:%m/%Y}", key="ab-mes")
        valor_ab = st.number_input(
            "Total até agora (R$)", min_value=0.0, value=informadas.get(mes_ab), step=100.0, format="%.2f",
            placeholder="deixe vazio para usar a estimativa", key=f"ab-valor-{mes_ab}",
        )
        if st.button("Salvar fatura em aberto", key="ab-ok"):
            try:
                with sessao() as s:
                    informar_fatura(s, mes_ab, valor_ab)
            except PlanejamentoInvalido as e:
                st.error(str(e))
            else:
                st.rerun()

# ---- resumo --------------------------------------------------------------------------------------------
minimo = par.reserva_minima
primeiro = r.iloc[0]
ultimo = r.iloc[-1]
menor = r.loc[r["saldo"].idxmin()]
c1, c2 = st.columns(2)
c1.metric("Saldo de partida", brl(dados.saldo_inicial), help=f"Saldo da conta no fim de {somar_meses(dados.primeiro_mes, -1):%m/%Y}")
c2.metric(f"Saldo em {rotulo_mes(ultimo['mes'])}", brl(ultimo["saldo"]),
          delta=brl(ultimo["saldo"] - dados.saldo_inicial))
c3, c4 = st.columns(2)
c3.metric("Menor saldo", brl(menor["saldo"]), help=f"Em {menor['mes']:%m/%Y}")
c4.metric("Resultado médio por mês", brl(r["resultado"].mean()))

negativo = primeiro_mes_negativo(r, minimo)
if negativo:
    ref = "abaixo do mínimo de " + brl_md(minimo) if minimo else "negativo"
    st.error(f"⚠️ O saldo da conta fica {ref} a partir de **{negativo:%m/%Y}**.")
else:
    st.success("O saldo da conta se mantém positivo em todo o período." if not minimo else "O saldo da conta não cai abaixo do mínimo no período.")

if escolhidos:
    dfim = ultimo["saldo"] - base.resumo.iloc[-1]["saldo"]
    dmenor = r["saldo"].min() - base.resumo["saldo"].min()
    st.info(f"Impacto dos cenários: **{brl_md(dfim)}** no saldo final e **{brl_md(dmenor)}** no menor saldo, em relação à linha base.")

# ---- gráficos -------------------------------------------------------------------------------------------
st.subheader("Saldo da conta")
series = {"Sem cenários": base.resumo, "Com cenários": r} if escolhidos else {"Saldo previsto": r}
st.plotly_chart(fig_saldo_previsto(series, t, minimo=minimo), key="g-saldo", **GRAFICO)

st.subheader("Receitas e gastos por mês")
st.plotly_chart(fig_fluxo_previsto(r, GRUPOS_GASTO, t), key="g-fluxo", **GRAFICO)

# ---- tabela mês a mês -----------------------------------------------------------------------------------
st.subheader("Mês a mês")
colunas = [rotulo_mes(m) for m in r["mes"]]
linhas = {"Receitas": r["receitas"].tolist()}
for g in GRUPOS_GASTO:
    if r[g].abs().sum() > 0:
        linhas[f"(−) {g}"] = r[g].tolist()
linhas["Resultado do mês"] = r["resultado"].tolist()
linhas["Saldo da conta"] = r["saldo"].tolist()
tab = pd.DataFrame(linhas, index=colunas).T
st.dataframe(tab.map(brl), width="stretch")
st.caption(
    f"{rotulo_mes(dados.primeiro_mes)} é o mês corrente: aparece inteiro, com receitas e gastos esperados "
    "(o que já aconteceu nele está no saldo de partida apenas até o mês anterior)."
)

# ---- detalhe do mês -------------------------------------------------------------------------------------
st.subheader("De onde vem cada número")
mes_det = st.selectbox("Mês", r["mes"].tolist(), format_func=lambda m: f"{m:%m/%Y}", key="det-mes")
det = com.detalhe[com.detalhe["mes"] == mes_det]
if det.empty:
    st.caption("Nada previsto neste mês.")
else:
    st.dataframe(
        [{"Grupo": x.grupo, "Item": x.item, "Valor": brl(x.valor)} for x in det.sort_values(["grupo", "valor"]).itertuples()],
        hide_index=True, width="stretch",
    )

# ---- poupança ---------------------------------------------------------------------------------------------
st.subheader("Poupança e reserva no fim do período")
p = com.poupanca.iloc[-1]
c1, c2, c3 = st.columns(3)
c1.metric("Poupança", brl(p["poupanca"]), delta=brl(p["poupanca"] - dados.poupanca_atual))
c2.metric("Reserva de emergência", brl(p["reserva"]), delta=brl(p["reserva"] - dados.reserva_atual))
c3.metric("Total", brl(p["total"]))
st.caption("Detalhe, saldos mês a mês e aportes na página **Poupança e reserva**.")

# ---- teste retroativo -----------------------------------------------------------------------------------
with st.expander("Quão confiável é a previsão? (teste retroativo)"):
    st.caption(
        "Refaço a previsão de meses passados usando só o que se sabia antes deles e comparo com o que aconteceu. "
        "Na conta, só as categorias que entram na previsão; no cartão, a fatura inteira (que inclui compras de "
        "categorias ignoradas, por isso o real costuma ser maior)."
    )
    bt = backtest(dados, par, meses=3)
    if bt.empty:
        st.info("Ainda não há histórico suficiente: o teste precisa de pelo menos um mês anterior ao testado.")
    else:
        def diff(prev, real):
            return None if pd.isna(prev) or pd.isna(real) or not real else (prev - real) / real

        st.dataframe(
            [
                {
                    "Mês": f"{x.mes:%m/%Y}",
                    "Conta prevista": None if pd.isna(x.conta_previsto) else brl(x.conta_previsto),
                    "Conta real": None if pd.isna(x.conta_real) else brl(x.conta_real),
                    "Erro conta": diff(x.conta_previsto, x.conta_real),
                    "Cartão previsto": None if pd.isna(x.cartao_previsto) else brl(x.cartao_previsto),
                    "Fatura real": None if pd.isna(x.cartao_real) else brl(x.cartao_real),
                    "Erro cartão": diff(x.cartao_previsto, x.cartao_real),
                }
                for x in bt.itertuples()
            ],
            hide_index=True, width="stretch",
            column_config={"Erro conta": st.column_config.NumberColumn(format="percent"),
                           "Erro cartão": st.column_config.NumberColumn(format="percent")},
        )
        st.caption("Erro negativo = a previsão ficou abaixo do que de fato foi gasto.")

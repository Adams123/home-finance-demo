"""Quanto posso guardar hoje: saldo das contas menos o que ainda precisa ser pago."""

import calendar
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st

from core.consultas_conta import NOMES_BANCOS
from core.folga import Movimento, adiantamento, calcular, movimentos_previstos, ordenar
from core.previsao import somar_meses
from ui import brl, brl_md, depositos_vistos, folga_base, previsao_dados

st.set_page_config(page_title="Quanto posso guardar", page_icon="🐷", layout="centered")
st.title("Quanto posso guardar")
st.caption("Quanto dá para mandar hoje para a poupança sem faltar dinheiro para a fatura e as contas.")

carregado = previsao_dados()
if carregado is None:
    st.info("Importe um extrato da conta para começar.")
    st.stop()
dados, par = carregado
saldos, dias = folga_base()
hoje = datetime.now(timezone(timedelta(hours=-3))).date()  # o servidor publicado roda em UTC
resultado = st.container()  # preenchido no fim, depois das correções na lista

st.subheader("Saldo de hoje em cada conta")
st.caption("Vem do último extrato. Se o saldo mudou desde então, corrija aqui.")
total = 0.0
for s in saldos:
    total += st.number_input(
        f"{NOMES_BANCOS[s.banco]} {s.conta or ''} (extrato de {s.ate:%d/%m})", value=s.saldo, step=100.0,
        format="%.2f", key=f"g-saldo-{s.banco}-{s.conta}",
    )

st.subheader("Até quando garantir")
prox = somar_meses(hoje.replace(day=1), 1)
fim = st.date_input("Garantir as contas até", value=prox.replace(day=calendar.monthrange(prox.year, prox.month)[1]),
                    min_value=hoje, format="DD/MM/YYYY", key="g-fim")
c1, c2 = st.columns(2)
dia_sal = c1.number_input("Dia em que o salário cai", 1, 31, 27, key="g-dia-sal")
dia_fat = c2.number_input("Dia do vencimento da fatura", 1, 31, 7, key="g-dia-fat")
margem = st.number_input("Folga que quero manter na conta (R$)", min_value=0.0, value=par.reserva_minima,
                         step=500.0, format="%.2f", key="g-margem")

st.subheader("O que ainda vai entrar e sair")
st.caption(
    "Preenchido com Receitas esperadas, Premissas de gastos e a fatura. Corrija valores e datas (ex.: "
    "salário proporcional), desmarque o que não vale ou acrescente linhas no fim. Entrada é positiva e "
    "saída negativa. As correções valem só para esta consulta."
)
mes_atual = hoje.replace(day=1)
depositos = depositos_vistos(mes_atual)
ja_recebido: dict[str, float] = {}
for r in dados.receitas:
    do_mes = {d.id: d for d in depositos.get(r.nome.casefold(), [])}
    if not do_mes or not r.vale_em(mes_atual):
        continue
    marcados = st.multiselect(
        f"Já caiu de **{r.nome}** ({brl_md(r.valor)}) este mês", list(do_mes),
        default=[d.id for d in adiantamento(list(do_mes.values()), r.valor)],
        format_func=lambda i, do_mes=do_mes: f"{do_mes[i].data:%d/%m} · {brl(do_mes[i].valor)} · {do_mes[i].descricao}",
        help="Marque os depósitos que fazem parte deste salário (ex.: o adiantamento). Só o restante "
        "entra na lista. Vêm da categoria com o mesmo nome da receita.",
        key=f"g-rec-{r.nome}",
    )
    ja_recebido[r.nome] = ja_recebido.get(r.nome, 0.0) + sum(do_mes[i].valor for i in marcados)
previstos = movimentos_previstos(dados, par, hoje, fim, dias, int(dia_sal), int(dia_fat), ja_recebido)
df = pd.DataFrame(
    {"Incluir": [True] * len(previstos), "Data": [m.data for m in previstos],
     "Descrição": [m.descricao for m in previstos], "Valor": [m.valor for m in previstos]}
)
editado = st.data_editor(
    df, hide_index=True, width="stretch", num_rows="dynamic", key=f"g-mov-{fim}-{dia_sal}-{dia_fat}-{sum(ja_recebido.values()):.2f}",
    column_config={
        "Incluir": st.column_config.CheckboxColumn(default=True),
        "Data": st.column_config.DateColumn(format="DD/MM/YY", default=hoje),
        "Valor": st.column_config.NumberColumn(format="R$ %.2f"),
    },
)
movimentos = ordenar([
    Movimento(l["Data"], l["Descrição"] or "", float(l["Valor"]))
    for l in editado.to_dict("records")
    if l["Incluir"] and pd.notna(l["Valor"]) and pd.notna(l["Data"])
])
contar = st.toggle(
    "Contar com o que ainda vai entrar", value=True, key="g-contar",
    help="Desligado: só o dinheiro que já está nas contas paga a fatura e as contas até a data escolhida.",
)
if not contar:
    movimentos = [m for m in movimentos if m.valor < 0]
f = calcular(total, movimentos, margem)

with resultado:
    st.metric("Pode guardar hoje", brl(f.pode_guardar))
    if contar:
        so_hoje = calcular(total, [m for m in movimentos if m.valor < 0], margem)
        if so_hoje.pode_guardar != f.pode_guardar:
            st.info(f"Sem contar com o que ainda vai entrar: **{brl_md(so_hoje.pode_guardar)}**.")
    if f.falta:
        st.error(f"Não dá para guardar: faltam {brl_md(f.falta)} para cobrir tudo com a folga.")
    onde = f"em {f.data_menor:%d/%m}, o ponto mais apertado" if f.data_menor else "hoje, o ponto mais apertado"
    st.caption(f"Saldo somado {brl_md(total)} · menor saldo previsto {brl_md(f.menor_saldo)} {onde}.")
    if any("estimada" in m.descricao for m in movimentos):
        st.warning("Há fatura só estimada. Informe o total atual em **Balanço futuro → Fatura em aberto**.")
    if not dados.premissas:
        st.warning("Nenhuma conta considerada: escolha os papéis em **Premissas de gastos**.")

if movimentos:
    with st.expander("Ver o saldo dia a dia"):
        st.dataframe(
            [{"Data": m.data, "Descrição": m.descricao, "Valor": brl(m.valor), "Saldo": brl(s)}
             for m, s in zip(movimentos, f.saldos)],
            hide_index=True, width="stretch", column_config={"Data": st.column_config.DateColumn(format="DD/MM/YY")},
        )
st.caption("O dinheiro está somado entre as contas: se o valor passar do saldo de uma, mova antes o da outra.")

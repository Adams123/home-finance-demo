"""Conciliação: cada pagamento de fatura no extrato deve casar com uma fatura importada de mesmo valor."""

import streamlit as st

from ui import brl, conciliacao_vista

st.set_page_config(page_title="Conciliação", page_icon="🔗", layout="centered")
st.title("Conciliação com o cartão")
st.caption(
    "Confere o que saiu da conta como pagamento da fatura (FATURA ITAU...) com as faturas já "
    "importadas em Gerenciamento de Cartão."
)

c = conciliacao_vista()
if not c.pagamentos and not c.faturas_sem_pagamento:
    st.info("Nenhum pagamento de fatura no extrato importado.")
    st.stop()

sem_fatura = [p for p in c.pagamentos if not p.fatura_importada]
st.metric("Pagamentos de fatura no extrato", len(c.pagamentos))
if sem_fatura:
    st.warning(
        f"{len(sem_fatura)} pagamento(s) cuja fatura não está importada (ou não foi identificada): "
        "importe a fatura do mês correspondente."
    )
else:
    st.success("Todos os pagamentos têm a fatura correspondente importada. ✅")

st.subheader("Pagamentos")
st.dataframe(
    [
        {
            "Pago em": p.data,
            "Valor": brl(p.valor),
            "Fatura": (
                "— não identificada —" if p.fatura_mes is None
                else f"{p.fatura_mes:%m/%Y}" + ("" if p.fatura_importada else " (fatura não importada)")
            ),
        }
        for p in c.pagamentos
    ],
    hide_index=True,
    width="stretch",
    column_config={"Pago em": st.column_config.DateColumn(format="DD/MM/YY")},
)

if c.faturas_sem_pagamento:
    st.subheader("Faturas sem pagamento no extrato")
    st.caption("Vencimento dentro do período do extrato, mas nenhum débito de mesmo valor.")
    st.dataframe(
        [{"Fatura": f"{f.mes:%m/%Y}", "Vencimento": f.vencimento, "Valor": brl(f.valor)} for f in c.faturas_sem_pagamento],
        hide_index=True,
        width="stretch",
        column_config={"Vencimento": st.column_config.DateColumn(format="DD/MM/YY")},
    )

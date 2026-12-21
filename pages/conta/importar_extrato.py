"""Gerenciamento de Conta: importação do extrato da conta corrente (Itaú .xls, Bradesco .csv ou Banco do Brasil .csv)."""

from datetime import date

import streamlit as st

from core.consultas_conta import NOMES_BANCOS as BANCOS
from core.importacao import meses_sem_fatura
from core.importacao_conta import importar_extrato
from core.parser_conta import ExtratoInvalido
from ui import brl, extratos_importados, sessao

st.title("Importar extrato")
st.caption(
    "Envie o extrato da conta corrente: Itaú (xls), Bradesco (csv) ou Banco do Brasil (csv); o banco é reconhecido pelo arquivo. "
    "Os saldos do arquivo são conferidos com os lançamentos. Reenviar o mesmo arquivo, ou outro extrato que se sobreponha a um já "
    "importado, não duplica nada."
)

arquivos = st.file_uploader(
    "Extratos (xls ou csv)", type=["xls", "xlsx", "csv"], accept_multiple_files=True
)
if arquivos and st.button("Importar", type="primary"):
    for arquivo in arquivos:
        try:
            with sessao() as s:
                r = importar_extrato(s, arquivo.getvalue(), arquivo.name)
        except ExtratoInvalido as e:
            st.error(f"{arquivo.name}: {e}")
            continue
        if r.arquivo_ja_importado:
            st.info(
                f"{arquivo.name}: já tinha sido importado. "
                + (f"Foram completados {r.futuros_gravados} lançamentos futuros que faltavam." if r.futuros_gravados
                   else "Nada foi alterado.")
            )
            continue
        st.success(
            f"Extrato {BANCOS[r.banco]} de {r.periodo_inicio:%d/%m/%Y} a {r.periodo_fim:%d/%m/%Y}: "
            f"{r.inseridas} lançamentos novos, {r.ignoradas_duplicadas} já existiam. "
            f"{r.classificadas_por_regra} classificados por regra."
        )
        if r.transferencias:
            st.info(
                f"{r.transferencias} transferência(s) entre suas contas identificada(s): "
                "ficam fora de entradas e saídas."
            )

# Depois do botão: assim o extrato recém-importado já aparece na lista.
st.subheader("Extratos importados")
importados = extratos_importados()
if not importados:
    st.caption("Nenhum extrato importado ainda.")
else:
    # Meses cobertos por algum extrato de cada conta; um buraco no meio quebra o saldo e o resultado.
    cobertos: dict[tuple, set] = {}
    ate: dict[tuple, date] = {}
    for e in importados:
        chave = (e.banco, e.conta)
        ate[chave] = max(ate.get(chave, e.periodo_fim), e.periodo_fim)
        ano, mes = e.periodo_inicio.year, e.periodo_inicio.month
        while (ano, mes) <= (e.periodo_fim.year, e.periodo_fim.month):
            cobertos.setdefault(chave, set()).add(date(ano, mes, 1))
            ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    for (banco, conta), meses in cobertos.items():
        if faltam := meses_sem_fatura(sorted(meses)):
            st.warning(
                f"{BANCOS[banco]} {conta or ''}: sem extrato em " + ", ".join(f"{m:%m/%Y}" for m in faltam)
                + ". Importe para completar o histórico."
            )
    if len({(d.year, d.month) for d in ate.values()}) > 1:
        st.warning(
            "As contas vão até datas diferentes ("
            + "; ".join(f"{BANCOS[b]} {c or ''}: {d:%d/%m/%Y}" for (b, c), d in ate.items())
            + "). Atualize a mais antiga: saldo, médias e previsão somam todas."
        )
    st.dataframe(
        [
            {
                "Banco": f"{BANCOS[e.banco]} {e.conta or ''}",
                "Período": f"{e.periodo_inicio:%d/%m/%y} a {e.periodo_fim:%d/%m/%y}",
                "Saldo inicial": brl(e.saldo_inicial),
                "Saldo final": brl(e.saldo_final),
                "Lançamentos novos": e.lancamentos,
                "Arquivo": e.arquivo,
                "Importado em": e.importado_em,
            }
            for e in importados
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "Importado em": st.column_config.DatetimeColumn(format="DD/MM/YY HH:mm", timezone="America/Sao_Paulo"),
        },
    )

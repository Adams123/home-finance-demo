"""Premissas de gastos: como cada categoria entra na previsão (recorrente, média ou ignorar)."""

import pandas as pd
import streamlit as st

from core.planejamento import PlanejamentoInvalido, cobertura, definir_papel, marcar_pontuais, salvar_parametros
from core.previsao import valor_da_premissa
from ui import (
    brl, brl_md, busca, categorias_vistas, lancamentos_conta_df, lancamentos_df, pontuais_vistos, premissas_vistas,
    previsao_dados, sessao,
)

st.set_page_config(page_title="Premissas de gastos", page_icon="🧮", layout="centered")
st.title("Premissas de gastos")
st.caption(
    "Escolha como cada categoria entra na previsão. **Recorrente**: repete o último valor (aluguel, "
    "previdência). **Média**: usa a média do histórico (alimentação, combustível, pets). **Ignorar** ou "
    "sem papel: fora da previsão (viagens, roupas) — use isso para gastos pontuais."
)

carregado = previsao_dados()
if carregado is None:
    st.info("Importe um extrato da conta (Gerenciamento de Conta) para começar: ele fornece o histórico e o saldo de partida.")
    st.stop()
dados, par = carregado

SEM_PAPEL = "—"
ROTULO_PAPEL = {"recorrente": "Recorrente", "media": "Média", "ignorar": "Ignorar"}
PAPEL_DE_ROTULO = {v: k for k, v in ROTULO_PAPEL.items()}


def gravar(acao, ok: str):
    try:
        with sessao() as s:
            acao(s)
    except PlanejamentoInvalido as e:
        st.error(str(e))
    else:
        st.toast(ok)
        st.rerun()


# ---- parâmetros do histórico ----------------------------------------------------------------------
st.subheader("Histórico usado nos cálculos")
JANELAS = [None, 1, 2, 3, 4, 6, 9, 12]
with st.form("parametros"):
    janela = st.selectbox(
        "Janela de cálculo", JANELAS, index=JANELAS.index(par.janela_meses) if par.janela_meses in JANELAS else 0,
        format_func=lambda n: "Toda a base" if n is None else f"Últimos {n} meses",
        help="Quantos meses completos entram nas médias. Meses sem gasto naquela categoria contam como zero.",
    )
    metodo = st.radio("Cálculo", ["media", "mediana"], index=["media", "mediana"].index(par.metodo), horizontal=True,
                      format_func=lambda m: "Média" if m == "media" else "Mediana (ignora meses fora do padrão)")
    novos = st.toggle(
        "Incluir novos parcelamentos (média)", value=par.incluir_novos_parcelamentos,
        help="As parcelas já contratadas entram sempre. Ligando, a previsão também supõe que você continuará "
        "fazendo compras parceladas no ritmo da janela. Deixe desligado para o cenário mínimo.",
    )
    if st.form_submit_button("Salvar", type="primary"):
        gravar(lambda s: salvar_parametros(s, janela_meses=janela, metodo=metodo, incluir_novos_parcelamentos=novos),
               "Parâmetros salvos")

st.caption(
    f"Base disponível: conta {len(dados.meses_conta)} mês(es) completo(s) · cartão {len(dados.meses_cartao)} fatura(s). "
    "O mês em andamento fica de fora das médias."
)

# ---- cobertura -------------------------------------------------------------------------------------
st.subheader("O que a previsão está cobrindo")
for origem, titulo in (("conta", "Conta (saídas)"), ("cartao", "Cartão (compras à vista)")):
    c = cobertura(dados, par, origem)
    if not c.total:
        st.caption(f"{titulo}: sem histórico na janela.")
        continue
    cols = st.columns(3)
    cols[0].metric(titulo, brl(c.total), help=f"Total gasto nos {c.meses} meses da janela")
    cols[1].metric("Em recorrentes e médias", f"{c.coberto / c.total:.0%}", help=brl(c.coberto))
    cols[2].metric("Fora da previsão", brl(c.ignorado + c.sem_categoria), help="Categorias ignoradas, sem papel ou sem categoria")
    if c.sem_categoria:
        st.warning(f"{titulo}: {brl_md(c.sem_categoria)} estão **sem categoria** e por isso fora da previsão. Classifique em Classificar.")


# ---- tabelas de categorias --------------------------------------------------------------------------
def tabela(origem: str, titulo: str):
    st.subheader(titulo)
    cats = [c for c in categorias_vistas(origem) if c.ativa]
    if not cats:
        st.info("Nenhuma categoria. Crie categorias na página Categorias desta seção.")
        return
    nome_de = {c.id: c.nome for c in cats}
    atuais = premissas_vistas()
    valor_usado = {p.rotulo: valor_da_premissa(p, dados, par) for p in dados.premissas if p.origem == origem}
    linhas = []
    for c in cats:
        pr = atuais.get((origem, c.id))
        linhas.append({
            "id": c.id,
            "Categoria": c.nome,
            "Pai": nome_de.get(c.pai_id, ""),
            "Papel": ROTULO_PAPEL.get(pr["papel"], SEM_PAPEL) if pr else SEM_PAPEL,
            "Valor fixo (R$)": pr["valor_override"] if pr else None,
            "Valor usado por mês": valor_usado.get(c.nome) if pr and pr["papel"] != "ignorar" else None,
        })
    df = pd.DataFrame(linhas)
    versao = st.session_state.get(f"prem-v-{origem}", 0)
    editado = st.data_editor(
        df, hide_index=True, width="stretch", key=f"prem-{origem}-{versao}",
        disabled=["id", "Categoria", "Pai", "Valor usado por mês"],
        column_config={
            "id": None,
            "Papel": st.column_config.SelectboxColumn(options=[SEM_PAPEL, *ROTULO_PAPEL.values()], required=True),
            "Valor fixo (R$)": st.column_config.NumberColumn(
                min_value=0.0, format="R$ %.2f", help="Opcional: no lugar do valor calculado do histórico."),
            "Valor usado por mês": st.column_config.NumberColumn(format="R$ %.2f"),
        },
    )
    mudou = [
        (int(a["id"]), a["Papel"], a["Valor fixo (R$)"])
        for (_, a), (_, b) in zip(editado.iterrows(), df.iterrows())
        if a["Papel"] != b["Papel"] or not (pd.isna(a["Valor fixo (R$)"]) and pd.isna(b["Valor fixo (R$)"]) or a["Valor fixo (R$)"] == b["Valor fixo (R$)"])
    ]
    if st.button(f"Salvar ({len(mudou)} alterações)", key=f"salvar-{origem}", disabled=not mudou, type="primary"):
        def aplicar(s):
            for cid, papel, fixo in mudou:
                definir_papel(s, origem, cid, None if papel == SEM_PAPEL else PAPEL_DE_ROTULO[papel],
                              None if pd.isna(fixo) else fixo)
        st.session_state[f"prem-v-{origem}"] = versao + 1
        gravar(aplicar, "Premissas salvas")
    st.caption("Escolher uma categoria pai vale também para as subcategorias, a menos que uma delas tenha papel próprio.")


tabela("conta", "Categorias da conta")
tabela("cartao", "Categorias do cartão")
st.caption("No cartão, só as compras **à vista** entram nas médias: as parceladas já estão nas parcelas contratadas.")

# ---- pontuais -----------------------------------------------------------------------------------------
st.subheader("Lançamentos pontuais")
st.caption(
    "Uma compra grande dentro de uma categoria de média (um eletrodoméstico em Casa, por exemplo) distorce o "
    "valor. Marque-a como pontual para tirá-la dos cálculos sem excluir a categoria."
)
lado = st.radio("Onde buscar", ["conta", "cartao"], horizontal=True, format_func=lambda o: "Conta" if o == "conta" else "Cartão")
marcados = pontuais_vistos(lado)
termo = st.text_input("Buscar lançamento", placeholder="ex.: magazine · 1.299,00", key=f"pont-termo-{lado}")
if termo.strip():
    achadas, total = busca(termo, False, lado)
    if not achadas:
        st.info("Nenhum lançamento encontrado.")
    else:
        st.caption(f"{total} encontrados" + (f" (mostrando {len(achadas)})" if total > len(achadas) else ""))
        df = pd.DataFrame({"id": a["id"], "Pontual": a["id"] in marcados, "Data": a["data"],
                           "Descrição": a["descricao"], "Valor": a["valor"]} for a in achadas)
        ed = st.data_editor(df, hide_index=True, width="stretch", key=f"pont-{lado}-{termo}",
                            disabled=["id", "Data", "Descrição", "Valor"],
                            column_config={"id": None, "Data": st.column_config.DateColumn(format="DD/MM/YY"),
                                           "Valor": st.column_config.NumberColumn(format="R$ %.2f")})
        marcar = [int(i) for i in ed[ed["Pontual"] & ~df["Pontual"]]["id"]]
        desmarcar = [int(i) for i in ed[~ed["Pontual"] & df["Pontual"]]["id"]]
        if st.button(f"Aplicar ({len(marcar) + len(desmarcar)} alterações)", disabled=not (marcar or desmarcar), key="pont-ok"):
            def aplicar_pont(s):
                marcar_pontuais(s, lado, marcar, True)
                marcar_pontuais(s, lado, desmarcar, False)
            gravar(aplicar_pont, "Pontuais atualizados")

if marcados:
    df_l = lancamentos_conta_df() if lado == "conta" else lancamentos_df()
    col_data = "data" if lado == "conta" else "data_compra"
    ja = df_l[df_l["id"].isin(marcados)]
    with st.expander(f"Já marcados como pontuais ({len(ja)})"):
        st.dataframe(
            [{"Data": getattr(r, col_data), "Descrição": r.descricao, "Valor": brl(abs(r.valor))} for r in ja.itertuples()],
            hide_index=True, width="stretch",
        )

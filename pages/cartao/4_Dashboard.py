"""Dashboard da fatura. Layout em coluna única para funcionar bem no celular.

Desempenho: os dados vêm de `ui.lancamentos_df` (cache) e cada seção com widgets próprios é um
`st.fragment`: mexer no seletor de um gráfico recalcula só aquela seção, não a página inteira.
Só os filtros do topo (fatura, categoria, pessoa, cartão) recalculam tudo.
"""

import zlib

import streamlit as st
from streamlit.errors import StreamlitAPIException

from core.consultas import (
    SEM_CATEGORIA,
    filtrar,
    fora_das_subcategorias,
    lancamentos_da_categoria,
    lancamentos_da_parcela_futura,
    opcoes_filtro,
    pais_com_filhas,
    parcelas_futuras,
    parcelas_futuras_por_categoria,
    por_categoria_pai,
    por_subcategoria,
    ranking_series,
    resumo,
    serie_mensal,
)
from paginas.por_categoria import secao_por_categoria
from graficos import (
    MAX_LINHAS,
    OUTRAS,
    agrupar_series,
    fig_categorias,
    fig_linhas,
    fig_multiplos,
    fig_parcelas_empilhado,
    fig_parcelas_futuras,
    interpretar_clique,
    rotulo_mes,
    tema,
)
from sincronia import antes_do_grafico, depois_do_grafico
from ui import brl, brl_md, lancamentos_df

st.set_page_config(page_title="Dashboard", page_icon="📊", layout="centered")
st.title("Dashboard")

try:
    escuro = st.context.theme.type == "dark"
except Exception:  # versões/ambientes sem st.context.theme
    escuro = False
t = tema(escuro)
GRAFICO = dict(config={"displayModeBar": False}, width="stretch")

df = lancamentos_df()

if df.empty:
    st.info("Nenhuma fatura importada ainda. Comece pela página inicial.")
    st.stop()

op = opcoes_filtro(df)

# Filtros num bloco só, acima dos gráficos. O mês da fatura é o filtro principal.
mes = st.selectbox("Fatura", op["meses"], format_func=lambda d: f"{d:%m/%Y}")
tem_filtro = any(st.session_state.get(k) for k in ("flt-cat", "flt-pessoa", "flt-cartao"))
with st.expander("Mais filtros", expanded=tem_filtro):  # aberto enquanto houver filtro ativo
    cats = st.multiselect("Categoria", op["categorias"], placeholder="Todas", key="flt-cat")
    pessoas = st.multiselect("Pessoa", op["pessoas"], placeholder="Todas", key="flt-pessoa")
    cartoes = st.multiselect("Cartão (final)", op["cartoes"], placeholder="Todos", key="flt-cartao")

filtros = dict(categorias=cats, pessoas=pessoas, cartoes=cartoes)
if cats or pessoas or cartoes:
    ativos = [f"{nome}: {', '.join(v)}" for nome, v in (("Categoria", cats), ("Pessoa", pessoas), ("Cartão", cartoes)) if v]
    st.caption("🔎 Filtros ativos (valem para todos os gráficos desta página) · " + " · ".join(ativos))
df_mes = filtrar(df, mes=mes, **filtros)
if df_mes.empty:
    st.warning("Nenhum lançamento com esses filtros.")
    st.stop()
r = resumo(df_mes)

# --- Total da fatura -------------------------------------------------------------
st.metric("Total da fatura", brl(r.total), help=f"{r.lancamentos} lançamentos")
if r.estornos:
    st.caption(f"Estornos no período (fora do total): {brl_md(r.estornos)}")

c1, c2 = st.columns(2)
c1.metric("À vista", brl(r.avista), help=f"{r.avista / r.total:.0%} da fatura" if r.total else None)
c2.metric("Parcelas", brl(r.parcelas), help=f"{r.parcelas / r.total:.0%} da fatura" if r.total else None)

# --- Parcelas ----------------------------------------------------------------------
st.subheader("Parcelas")
p1, p2 = st.columns(2)
p1.metric("Novas (parcela 1)", brl(r.parcelas_novas), help="Compras parceladas feitas nesta fatura")
p2.metric("De compras antigas", brl(r.parcelas_antigas), help="Parcela 2 em diante")
st.metric(
    "Saldo futuro comprometido",
    brl(r.saldo_futuro),
    help="Valor de cada parcela × parcelas que ainda faltam, depois desta fatura.",
)


# --- Barras por categoria, clicáveis -------------------------------------------------
def tabela_categorias(g):
    st.dataframe(
        g.assign(total=g["total"].map(brl), pct=g["pct"].map("{:.1%}".format)).rename(
            columns={"categoria": "Categoria", "total": "Total", "pct": "%"}
        ),
        hide_index=True,
        width="stretch",
    )


def barras_com_detalhe(df_mes, t, chave: str, g, nivel: str, base: str = "da fatura"):
    """Gráfico de barras em que clicar numa barra lista os lançamentos que a compõem.

    O clique e o dropdown "Ver lançamentos de" são uma seleção só (ver `sincronia.py`): clicar
    preenche o dropdown e escolher no dropdown realça a barra. Clicar de novo na barra desmarca.
    """
    nomes = list(g["categoria"])
    selecionada, versao = antes_do_grafico(st.session_state, chave, nomes)
    evento = st.plotly_chart(
        fig_categorias(g, t, base=base, selecionada=selecionada),
        on_select="rerun", selection_mode="points", key=f"barras-{chave}-{versao}", **GRAFICO,
    )
    pontos = ((evento or {}).get("selection") or {}).get("points") or []
    clicada = pontos[0].get("y") if pontos else None
    rotulo = depois_do_grafico(st.session_state, chave, clicada, nomes)  # antes de criar o dropdown
    if rotulo != selecionada:
        # O clique acabou de mudar a seleção, mas o gráfico desta rodada foi desenhado com a anterior.
        # Redesenha só este bloco, já com o dropdown e o realce da barra em sincronia.
        try:
            st.rerun(scope="fragment")
        except StreamlitAPIException:  # numa rodada completa (ex.: mudou um filtro) não há fragmento a refazer
            st.rerun()
    st.selectbox(
        "Ver lançamentos de", [None, *nomes], key=f"ver-{chave}",
        format_func=lambda n: "— clique numa barra ou escolha aqui —" if n is None else n,
    )
    if rotulo is None:
        return
    det = lancamentos_da_categoria(df_mes, nivel, rotulo)
    st.markdown(f"**{rotulo}** · {len(det)} lançamentos · {brl_md(det['valor'].sum())}")
    st.dataframe(
        det[["data_compra", "descricao", "valor", "parcela", "categoria", "pessoa"]],
        hide_index=True,
        width="stretch",
        column_config={
            "data_compra": st.column_config.DateColumn("Data", format="DD/MM/YY"),
            "descricao": "Descrição",
            "valor": st.column_config.NumberColumn("Valor", format="R$ %.2f"),
            "parcela": "Parcela",
            "categoria": "Categoria",
            "pessoa": "Pessoa",
        },
    )


@st.fragment
def secao_pai(df_mes, t):
    st.subheader("Por categoria pai")
    st.caption("As subcategorias somam no total do pai. Clique numa barra para ver os lançamentos.")
    g_pai = por_categoria_pai(df_mes)
    barras_com_detalhe(df_mes, t, "pai", g_pai, "pai")
    with st.expander("Ver como tabela"):
        tabela_categorias(g_pai)


@st.fragment
def secao_sub(df_mes, t):
    st.subheader("Por subcategoria")
    pais = pais_com_filhas(df_mes)
    if not pais:
        st.info("Nenhuma subcategoria em uso nesta fatura. Defina o pai de uma categoria em **Categorias**.")
        return
    pai = st.selectbox("Categoria pai", [None, *pais], format_func=lambda p: "Todas" if p is None else p)
    g_sub = por_subcategoria(df_mes, pai)
    barras_com_detalhe(df_mes, t, f"sub-{pai}", g_sub, "sub", base="do total das subcategorias")
    fora = fora_das_subcategorias(df_mes, pai)
    if fora:
        st.caption(f"Fora deste gráfico: {brl_md(fora)} em lançamentos classificados direto no pai ou sem categoria.")
    with st.expander("Ver como tabela"):
        tabela_categorias(g_sub)


secao_pai(df_mes, t)
secao_sub(df_mes, t)

def tabela_mensal(longo, series):
    """Valores por mês de cada série (alternativa em tabela aos gráficos de evolução)."""
    tab = longo[longo["serie"].isin(series)].pivot(index="serie", columns="mes_fatura", values="valor")
    tab.columns = [rotulo_mes(m) for m in tab.columns]
    st.dataframe(tab.loc[series].map(brl), width="stretch")


# --- Evolução mensal (linhas) --------------------------------------------------------
@st.fragment
def secao_evolucao(df_todos, filtros_chave, t):
    st.subheader("Evolução mensal")
    st.caption("Gasto por mês da fatura. Respeita os filtros de categoria, pessoa e cartão.")
    MODOS = {
        "Total": "total",
        "À vista × parcelas": "parcelamento",
        "Por categoria pai": "pai",
        "Por subcategoria": "sub",
    }
    modo = st.radio("Mostrar", list(MODOS), horizontal=True, label_visibility="collapsed")
    nivel = MODOS[modo]
    longo = serie_mensal(df_todos, nivel)

    if longo.empty:
        st.info("Nenhuma subcategoria em uso para mostrar." if nivel == "sub" else "Sem dados para este filtro.")
    elif longo["mes_fatura"].nunique() < 2:
        st.info("Importe mais faturas para ver a evolução entre meses.")
    else:
        ranking = ranking_series(df_todos, nivel)
        selecionadas = ranking
        if nivel in ("pai", "sub"):
            # Padrão: as categorias que mais gastam. "Sem categoria" fica de fora (continua selecionável).
            mais_gastam = [x for x in ranking if x != SEM_CATEGORIA][:5] or ranking[:5]
            # A chave muda com os filtros, para o padrão valer de novo quando o conjunto de categorias muda.
            assinatura = format(zlib.crc32(repr((filtros_chave, ranking)).encode()), "x")
            selecionadas = st.multiselect(
                "Categorias no gráfico", ranking, default=mais_gastam, max_selections=MAX_LINHAS,
                key=f"linhas-{nivel}-{assinatura}", help=f"Até {MAX_LINHAS} por vez; a cor de cada categoria é fixa.",
            )
        if selecionadas:
            st.plotly_chart(fig_linhas(longo, ranking, t, selecionadas), **GRAFICO)
            if nivel == "sub":
                fora_sub = fora_das_subcategorias(df_todos)
                if fora_sub:
                    st.caption(f"Fora deste gráfico: {brl_md(fora_sub)} sem subcategoria, somando todos os meses.")
            with st.expander("Ver como tabela"):
                tabela_mensal(longo, selecionadas)
        else:
            st.info("Escolha ao menos uma categoria.")


df_todos = filtrar(df, **filtros)
filtros_chave = repr((cats, pessoas, cartoes))  # muda com os filtros: o padrão dos seletores volta a valer
secao_evolucao(df_todos, filtros_chave, t)

# --- Um gráfico por categoria ----------------------------------------------------------
@st.fragment
def secao_multiplos(df_todos, filtros_chave, t):
    st.subheader("Um gráfico por categoria")
    st.caption(
        "Cada categoria no seu próprio gráfico, na ordem de gasto, para ver o ritmo de todas de uma vez. "
        "Escolha quais exibir; aqui não há limite de categorias. Respeita os filtros de categoria, pessoa e cartão."
    )
    nivel_m = st.radio("Agrupar por", ["Categoria pai", "Subcategoria"], horizontal=True, key="mult-nivel")
    nivel_m = "pai" if nivel_m == "Categoria pai" else "sub"
    mesma_escala = st.toggle(
        "Mesma escala", value=True, key="mult-escala",
        help="Ligado: todos os gráficos com o mesmo eixo, para comparar o tamanho do gasto. "
        "Desligado: cada um na sua escala, para ver melhor o formato das categorias menores.",
    )

    longo_m = serie_mensal(df_todos, nivel_m)
    ranking_m = ranking_series(df_todos, nivel_m)
    if longo_m.empty or not ranking_m:
        st.info("Nenhuma subcategoria em uso para mostrar." if nivel_m == "sub" else "Sem dados para este filtro.")
    elif longo_m["mes_fatura"].nunique() < 2:
        st.info("Importe mais faturas para ver a evolução entre meses.")
    else:
        # Padrão: todas as categorias, menos "Sem categoria" (continua selecionável). A chave muda
        # com o nível e os filtros, para o padrão valer de novo quando o conjunto de categorias muda.
        todas_reais = [x for x in ranking_m if x != SEM_CATEGORIA] or ranking_m
        assinatura_m = format(zlib.crc32(repr((nivel_m, filtros_chave, ranking_m)).encode()), "x")
        chave_m = f"mult-cats-{assinatura_m}"
        b1, b2, _ = st.columns([1, 1, 3])
        b1.button("Todas", key="mult-todas", on_click=lambda: st.session_state.update({chave_m: list(ranking_m)}))
        b2.button("Nenhuma", key="mult-nenhuma", on_click=lambda: st.session_state.update({chave_m: []}))
        escolhidas_m = st.multiselect(
            "Categorias exibidas", ranking_m,
            default=None if chave_m in st.session_state else todas_reais,
            key=chave_m, placeholder="Escolha as categorias",
        )
        exibir_m = [x for x in ranking_m if x in escolhidas_m]  # na ordem de gasto, não na ordem do clique
        if exibir_m:
            st.plotly_chart(fig_multiplos(longo_m, exibir_m, t, mesma_escala=mesma_escala), **GRAFICO)
            st.caption(f"{len(exibir_m)} de {len(ranking_m)} categorias · valores em R$ por mês da fatura.")
            with st.expander("Ver como tabela"):
                tabela_mensal(longo_m, exibir_m)
        else:
            st.info("Escolha ao menos uma categoria.")


secao_multiplos(df_todos, filtros_chave, t)

# --- Parcelas futuras ------------------------------------------------------------------
def detalhe_parcelas(df_mes, mes, nivel=None, rotulos=None, titulo=""):
    """Lista as compras cujas parcelas compõem a barra (ou o trecho da barra) escolhida."""
    det = lancamentos_da_parcela_futura(df_mes, mes, nivel, rotulos)
    n = len(det)
    st.markdown(f"**{titulo}** · {n} parcela{'s' if n != 1 else ''} · {brl_md(det['valor'].sum())}")
    st.dataframe(
        det[["data_compra", "descricao", "valor", "parcela", "categoria", "pessoa"]],
        hide_index=True,
        width="stretch",
        column_config={
            "data_compra": st.column_config.DateColumn("Compra", format="DD/MM/YY"),
            "descricao": "Descrição",
            "valor": st.column_config.NumberColumn("Valor da parcela", format="R$ %.2f"),
            "parcela": st.column_config.TextColumn("Parcela do mês", help="Número da parcela que vence nesse mês"),
            "categoria": "Categoria",
            "pessoa": "Pessoa",
        },
    )


@st.fragment
def secao_parcelas(df_mes, t):
    st.subheader("Parcelas futuras")
    st.caption(
        "O que já está comprometido nos próximos meses, a partir da fatura selecionada. "
        "Clique numa barra (ou num trecho da pilha) para ver as compras que a compõem."
    )
    pf = parcelas_futuras(df_mes)
    if pf.empty:
        st.success("Nenhuma parcela futura. 🎉")
        return

    meses_por_rotulo = {rotulo_mes(m): m for m in pf["mes"]}
    MODOS_PF = {"Total": None, "Por categoria pai": "pai", "Por subcategoria": "sub"}
    modo_pf = st.radio(
        "Exibir parcelas futuras", list(MODOS_PF), horizontal=True, key="pf-modo", label_visibility="collapsed"
    )
    nivel_pf = MODOS_PF[modo_pf]
    chave = f"pf-barras-{nivel_pf}"  # uma seleção por modo: trocar de modo não herda o clique do outro
    seletor_mes = lambda: st.selectbox(  # noqa: E731  (alternativa ao clique, útil no celular)
        "Ver parcelas de", [None, *meses_por_rotulo], key=f"pf-mes-{nivel_pf}",
        format_func=lambda r: "— clique numa barra ou escolha aqui —" if r is None else r,
    )

    if nivel_pf is None:
        evento = st.plotly_chart(
            fig_parcelas_futuras(pf, t), on_select="rerun", selection_mode="points", key=chave, **GRAFICO
        )
        clicado, _ = interpretar_clique(((evento or {}).get("selection") or {}).get("points"))
        rotulo_mes_sel = seletor_mes() or (clicado if clicado in meses_por_rotulo else None)
        if rotulo_mes_sel:
            detalhe_parcelas(df_mes, meses_por_rotulo[rotulo_mes_sel], titulo=f"Vencem em {rotulo_mes_sel}")
        with st.expander("Ver como tabela"):
            st.dataframe(
                pf.assign(mes=pf["mes"].map(rotulo_mes), valor=pf["valor"].map(brl)).rename(
                    columns={"mes": "Mês", "valor": "Valor", "qtd": "Parcelas"}
                ),
                hide_index=True,
                width="stretch",
            )
        return

    pf_cat = parcelas_futuras_por_categoria(df_mes, nivel_pf)
    _, empilhadas = agrupar_series(pf_cat, "mes")
    evento = st.plotly_chart(
        fig_parcelas_empilhado(pf_cat, t), on_select="rerun", selection_mode="points", key=chave, **GRAFICO
    )
    clicado_mes, clicada_serie = interpretar_clique(((evento or {}).get("selection") or {}).get("points"), empilhadas)
    if OUTRAS in empilhadas:
        st.caption(
            f"Mostrando as {len(empilhadas) - 1} categorias com mais valor a vencer; "
            f"as demais estão somadas em '{OUTRAS}' (a tabela abaixo traz todas)."
        )
    c1, c2 = st.columns(2)
    with c1:
        escolha_mes = seletor_mes()
    with c2:
        escolha_serie = st.selectbox(
            "Categoria", [None, *empilhadas], key=f"pf-cat-{nivel_pf}",
            format_func=lambda r: "Todas" if r is None else r,
        )
    rotulo_mes_sel = escolha_mes or (clicado_mes if clicado_mes in meses_por_rotulo else None)
    serie_sel = escolha_serie or (clicada_serie if rotulo_mes_sel == clicado_mes else None)
    if rotulo_mes_sel:
        if serie_sel is None:
            rotulos, titulo = None, f"Vencem em {rotulo_mes_sel}"
        elif serie_sel == OUTRAS:  # 'Outras' junta todas as categorias fora das 7 maiores
            rotulos = [x for x in pf_cat["serie"].unique() if x not in empilhadas[:-1]]
            titulo = f"{OUTRAS} em {rotulo_mes_sel}"
        else:
            rotulos, titulo = [serie_sel], f"{serie_sel} em {rotulo_mes_sel}"
        detalhe_parcelas(df_mes, meses_por_rotulo[rotulo_mes_sel], nivel_pf if serie_sel else None, rotulos, titulo)
    elif escolha_serie:
        st.caption("Escolha também o mês, ou clique na barra do mês, para ver as parcelas dessa categoria.")
    with st.expander("Ver como tabela"):
        tab = pf_cat.pivot(index="serie", columns="mes", values="valor").fillna(0.0)
        tab = tab.loc[tab.sum(axis=1).sort_values(ascending=False).index]
        tab.columns = [rotulo_mes(m) for m in tab.columns]
        tab["Total"] = tab.sum(axis=1)
        st.dataframe(tab.map(brl), width="stretch")


secao_parcelas(df_mes, t)
secao_por_categoria(df_todos, mes, "cartao")

"""Gráficos Plotly do dashboard (camada de UI, mas sem depender do Streamlit).

Regras de design (skill dataviz):
- Uma pergunta por gráfico, um eixo só (nunca dois eixos y).
- Série única = uma cor (identidade vem do rótulo do eixo, não de arco-íris).
- Várias séries (categorias, à vista × parcelas) = slots da paleta categórica, em ordem fixa e
  atribuídos pela posição no ranking (não pela seleção), com legenda sempre visível.
- Texto usa a cor de texto do tema, nunca a cor da série. Grade discreta.
- Tooltip (hover) em todas as barras; valores em formato brasileiro (separators=",.").
"""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# Paleta de referência da skill, validada para as duas superfícies.
CLARO = {
    "serie1": "#2a78d6", "serie2": "#eb6834",
    "texto": "#0b0b0b", "texto2": "#52514e", "grade": "rgba(0,0,0,0.08)", "superficie": "#fcfcfb",
    # slots 1-8, nesta ordem fixa (azul, laranja, água, amarelo, magenta, verde, violeta, vermelho)
    "cat": ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"],
    "neutro": "#a3a29c",  # "Outras": o que foi agrupado, sem identidade própria
}
ESCURO = {
    "serie1": "#3987e5", "serie2": "#d95926",
    "texto": "#f0efec", "texto2": "#c3c2b7", "grade": "rgba(255,255,255,0.10)", "superficie": "#1a1a19",
    "cat": ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"],
    "neutro": "#7d7c76",
}
MAX_LINHAS = 8  # a paleta categórica validada tem 8 cores; mais séries que isso não se distinguem
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def tema(escuro: bool) -> dict:
    return ESCURO if escuro else CLARO


def rotulo_mes(d) -> str:
    return f"{MESES[d.month - 1]}/{str(d.year)[2:]}"


def _base(fig: go.Figure, t: dict, altura: int) -> go.Figure:
    fig.update_layout(
        height=altura,
        margin=dict(l=8, r=8, t=24, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=t["texto2"], size=13),
        separators=",.",
        dragmode=False,  # no celular, arrastar o gráfico atrapalha a rolagem da página
        hoverlabel=dict(bgcolor=t["superficie"], font_color=t["texto"]),
    )
    fig.update_xaxes(gridcolor=t["grade"], zeroline=False, fixedrange=True)
    fig.update_yaxes(gridcolor=t["grade"], zeroline=False, fixedrange=True)
    return fig


def _reais(v: float) -> str:
    return f"R$ {v:,.0f}".replace(",", ".")


def fig_categorias(g: pd.DataFrame, t: dict, base: str = "da fatura", selecionada: str | None = None) -> go.Figure:
    """Barras horizontais ordenadas: magnitude por categoria, todas as categorias, sem limite.

    A altura cresce com o número de barras; rótulo de valor em cada barra. `selecionada` (nome da
    categoria) realça essa barra e esmaece as outras, igual ao que o clique faz."""
    g = g.iloc[::-1]  # maior no topo
    fig = go.Figure(
        go.Bar(
            x=g["total"], y=g["categoria"], orientation="h",
            marker=dict(color=t["serie1"], cornerradius=4),
            text=[f"{_reais(v)} · {p:.0%}" for v, p in zip(g["total"], g["pct"])],
            textposition="outside", cliponaxis=False, textfont=dict(color=t["texto"]),
            customdata=g["pct"],
            hovertemplate="<b>%{y}</b><br>R$ %{x:,.2f}<br>%{customdata:.1%} " + base + "<extra></extra>",
        )
    )
    fig.update_layout(bargap=0.35, showlegend=False, clickmode="event+select")
    fig.update_traces(selected=dict(marker=dict(opacity=1)), unselected=dict(marker=dict(opacity=0.35)))
    ordem_y = list(fig.data[0].y)  # as barras estão em ordem inversa (a maior fica no topo)
    if selecionada in ordem_y:
        fig.update_traces(selectedpoints=[ordem_y.index(selecionada)])
    fig.update_xaxes(visible=False, range=[0, g["total"].max() * 1.45])
    fig.update_yaxes(showgrid=False, automargin=True)
    return _base(fig, t, max(220, 38 * len(g) + 40))


def fig_linhas(longo: pd.DataFrame, ranking: list[str], t: dict, selecionadas: list[str] | None = None) -> go.Figure:
    """Linhas por mês da fatura: uma série (total) ou várias (categorias, à vista × parcelas).

    - `longo`: colunas mes_fatura, serie, valor (de `core.consultas.serie_mensal`).
    - `ranking`: todas as séries do nível, por gasto total. A cor de cada série vem da posição
      dela aqui, e não da seleção: marcar ou desmarcar outras não repinta as que ficam.
    - Legenda sempre visível com 2+ séries; valor do último mês escrito na linha com até 4 séries.
    - Marcadores com anel de 2px da cor da superfície; grade discreta; hover unificado por mês.
    """
    series = [x for x in (selecionadas or ranking) if x in set(longo["serie"])][:MAX_LINHAS]
    meses = [rotulo_mes(m) for m in sorted(longo["mes_fatura"].unique())]
    fig = go.Figure()
    for nome in series:
        d = longo[longo["serie"] == nome].sort_values("mes_fatura")
        cor = t["cat"][ranking.index(nome) % len(t["cat"])] if nome in ranking else t["serie1"]
        rotulos = [""] * (len(d) - 1) + [_reais(d["valor"].iloc[-1])] if len(series) <= 4 else None
        fig.add_scatter(
            x=[rotulo_mes(m) for m in d["mes_fatura"]], y=d["valor"], name=nome,
            mode="lines+markers+text" if rotulos else "lines+markers",
            line=dict(color=cor, width=2),
            marker=dict(color=cor, size=8, line=dict(color=t["superficie"], width=2)),
            text=rotulos, textposition="top center", textfont=dict(color=t["texto"]), cliponaxis=False,
            hovertemplate="R$ %{y:,.2f}<extra>" + nome + "</extra>",
        )
    topo = longo[longo["serie"].isin(series)]["valor"].max() if series else 0
    fig.update_layout(
        hovermode="x unified",
        showlegend=len(series) >= 2,
        legend=dict(orientation="h", y=1.15, x=0, font=dict(color=t["texto2"])),
    )
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(range=[0, (topo or 1) * 1.2], tickprefix="R$ ", tickformat=",.0f")
    return _base(fig, t, 340 if len(series) > 4 else 300)


def fig_multiplos(
    longo: pd.DataFrame, ranking: list[str], t: dict, colunas: int = 2, mesma_escala: bool = True
) -> go.Figure:
    """Um gráfico pequeno por categoria (small multiples), na ordem de `ranking`.

    - Cada painel tem uma série só, então todos usam a mesma cor; a identidade é o título.
    - `mesma_escala=True` (padrão): todos os painéis com o mesmo eixo y, para comparar o tamanho
      do gasto entre categorias. False: cada painel na própria escala, para ver só o formato.
    - Eixo x só mostra o primeiro e o último mês, para não poluir painéis estreitos.
    """
    series = [x for x in ranking if x in set(longo["serie"])]
    meses = sorted(longo["mes_fatura"].unique())
    rotulos = [rotulo_mes(m) for m in meses]
    linhas = max(1, math.ceil(len(series) / colunas))
    totais = longo.groupby("serie")["valor"].sum()
    titulos = [f"{n}<br><sup>{_reais(totais[n])} no período</sup>" for n in series]
    fig = make_subplots(
        rows=linhas, cols=colunas, subplot_titles=titulos,
        shared_yaxes="all" if mesma_escala else False,
        vertical_spacing=min(0.12, 0.5 / linhas), horizontal_spacing=0.10,
    )
    topo_geral = longo[longo["serie"].isin(series)]["valor"].max() if series else 0
    for i, nome in enumerate(series):
        d = longo[longo["serie"] == nome].sort_values("mes_fatura")
        linha, coluna = i // colunas + 1, i % colunas + 1
        fig.add_scatter(
            x=[rotulo_mes(m) for m in d["mes_fatura"]], y=d["valor"], name=nome, showlegend=False,
            mode="lines+markers", line=dict(color=t["serie1"], width=2),
            marker=dict(color=t["serie1"], size=6, line=dict(color=t["superficie"], width=1.5)),
            hovertemplate="%{x}: R$ %{y:,.2f}<extra>" + nome + "</extra>",
            row=linha, col=coluna,
        )
        topo = topo_geral if mesma_escala else d["valor"].max()
        fig.update_yaxes(range=[0, (topo or 1) * 1.15], row=linha, col=coluna)
    fig.update_xaxes(
        type="category", categoryarray=rotulos, tickmode="array",
        tickvals=[rotulos[0], rotulos[-1]] if rotulos else [], showgrid=False, tickfont=dict(size=10),
    )
    fig.update_yaxes(tickformat=",.0f", tickfont=dict(size=10))
    fig.update_annotations(font=dict(size=12, color=t["texto"]))  # títulos dos painéis
    return _base(fig, t, linhas * 200 + 40)


OUTRAS = "Outras"


def agrupar_series(longo: pd.DataFrame, coluna_tempo: str, maximo: int = len(CLARO["cat"])) -> tuple[pd.DataFrame, list[str]]:
    """Mantém as `maximo - 1` maiores séries (por soma de valor) e junta o resto em 'Outras'.

    Só junta quando há mais séries que cores (`maximo`): a 9ª série nunca ganha uma cor inventada.
    Devolve (tabela agrupada, nomes na ordem de empilhamento: maior primeiro, 'Outras' por último).
    """
    ordem = list(longo.groupby("serie")["valor"].sum().sort_values(ascending=False).index)
    if len(ordem) <= maximo:
        return longo, ordem
    fica = ordem[: maximo - 1]
    novo = longo.assign(serie=longo["serie"].where(longo["serie"].isin(fica), OUTRAS))
    novo = novo.groupby([coluna_tempo, "serie"], as_index=False)["valor"].sum()
    return novo, [*fica, OUTRAS]


def fig_parcelas_empilhado(longo: pd.DataFrame, t: dict) -> go.Figure:
    """Barras empilhadas por mês futuro, uma cor por categoria (colunas mes, serie, valor).

    A cor vem da posição da categoria no ranking de valor a vencer. Com mais categorias que
    cores, as menores viram 'Outras' (cinza). 2px da cor da superfície separam os segmentos.
    """
    agrupado, ordem = agrupar_series(longo, "mes")
    meses = sorted(agrupado["mes"].unique())
    rotulos = [rotulo_mes(m) for m in meses]
    fig = go.Figure()
    for i, nome in enumerate(ordem):
        d = agrupado[agrupado["serie"] == nome].set_index("mes")["valor"].reindex(meses, fill_value=0.0)
        cor = t["neutro"] if nome == OUTRAS else t["cat"][i % len(t["cat"])]
        fig.add_bar(
            x=rotulos, y=d.values, name=nome,
            marker=dict(color=cor, line=dict(color=t["superficie"], width=2)),
            hovertemplate="R$ %{y:,.2f}<extra>" + nome + "</extra>",
        )
    totais = agrupado.groupby("mes")["valor"].sum().reindex(meses)
    fig.add_scatter(  # total no topo da pilha, em cor de texto (não da série)
        x=rotulos, y=totais.values, mode="text", text=[_reais(v) for v in totais.values],
        textposition="top center", textfont=dict(color=t["texto"]), showlegend=False, hoverinfo="skip",
    )
    fig.update_layout(
        barmode="stack", bargap=0.35, hovermode="closest", clickmode="event+select",
        legend=dict(orientation="h", y=1.18, x=0, font=dict(color=t["texto2"])),
    )
    fig.update_traces(  # o trecho clicado fica em destaque e os outros esmaecem
        selected=dict(marker=dict(opacity=1)), unselected=dict(marker=dict(opacity=0.35)), selector=dict(type="bar")
    )
    fig.update_yaxes(visible=False, range=[0, totais.max() * 1.2])
    fig.update_xaxes(showgrid=False, type="category", categoryorder="array", categoryarray=rotulos)
    return _base(fig, t, 360 if len(ordem) > 4 else 320)


def interpretar_clique(pontos: list[dict] | None, ordem_series: list[str] | None = None) -> tuple[str | None, str | None]:
    """Traduz a seleção do Plotly em (rótulo do eixo x, nome da série).

    `pontos`: a lista `selection.points` devolvida pelo Streamlit. Em gráfico empilhado, passe
    `ordem_series` (a ordem em que as barras foram adicionadas): o `curve_number` do ponto indica a
    série. Cliques fora dessas barras (ex.: no rótulo do total) devolvem (None, None).
    """
    if not pontos:
        return None, None
    p = pontos[0]
    if ordem_series is None:
        return p.get("x"), None
    i = p.get("curve_number")
    if isinstance(i, int) and 0 <= i < len(ordem_series):
        return p.get("x"), ordem_series[i]
    return None, None


def fig_parcelas_futuras(pf: pd.DataFrame, t: dict) -> go.Figure:
    """Quanto já está comprometido em cada mês futuro (série única)."""
    meses = [rotulo_mes(m) for m in pf["mes"]]
    fig = go.Figure(
        go.Bar(
            x=meses, y=pf["valor"], marker=dict(color=t["serie1"], cornerradius=4),
            text=[_reais(v) for v in pf["valor"]], textposition="outside", cliponaxis=False,
            textfont=dict(color=t["texto"]),
            customdata=pf["qtd"],
            hovertemplate="%{x}<br>R$ %{y:,.2f}<br>%{customdata} parcelas<extra></extra>",
        )
    )
    fig.update_layout(bargap=0.35, showlegend=False, clickmode="event+select")
    fig.update_traces(selected=dict(marker=dict(opacity=1)), unselected=dict(marker=dict(opacity=0.35)))
    fig.update_yaxes(visible=False, range=[0, pf["valor"].max() * 1.25])
    fig.update_xaxes(showgrid=False, type="category")
    return _base(fig, t, 300)


# ---- conta (regime de caixa) ----------------------------------------------------------------------


def fig_entradas_saidas(ev: pd.DataFrame, t: dict) -> go.Figure:
    """Barras agrupadas por mês: entradas x saídas (duas séries, legenda visível)."""
    meses = [rotulo_mes(m) for m in ev["mes"]]
    fig = go.Figure()
    for coluna, nome, cor in (("entradas", "Entradas", t["serie1"]), ("saidas", "Saídas", t["serie2"])):
        fig.add_bar(
            x=meses, y=ev[coluna], name=nome, marker=dict(color=cor, cornerradius=4),
            text=[_reais(v) for v in ev[coluna]], textposition="outside", cliponaxis=False,
            textfont=dict(color=t["texto"]), hovertemplate="R$ %{y:,.2f}<extra>" + nome + "</extra>",
        )
    topo = max(ev["entradas"].max(), ev["saidas"].max(), 1)
    fig.update_layout(barmode="group", bargap=0.3, legend=dict(orientation="h", y=1.15, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(range=[0, topo * 1.25], tickprefix="R$ ", tickformat=",.0f")
    return _base(fig, t, 320)


def fig_saldo(sd: pd.DataFrame, t: dict) -> go.Figure:
    """Linha do saldo ao fim de cada dia com movimento."""
    fig = go.Figure(
        go.Scatter(
            x=sd["data"], y=sd["saldo"], mode="lines", line=dict(color=t["serie1"], width=2, shape="hv"),
            hovertemplate="%{x|%d/%m/%Y}<br>R$ %{y:,.2f}<extra></extra>",
        )
    )
    fig.update_xaxes(showgrid=False, tickformat="%d/%m")
    fig.update_yaxes(tickprefix="R$ ", tickformat=",.0f", rangemode="tozero")
    return _base(fig, t, 280)


# ---- planejamento (previsão) -----------------------------------------------------------------------


def fig_saldo_previsto(series: dict[str, pd.DataFrame], t: dict, minimo: float = 0.0, inicio: float | None = None) -> go.Figure:
    """Saldo da conta mês a mês. Uma linha por situação (ex.: base × com cenários); legenda visível
    com 2+ linhas. Linha de referência tracejada na reserva mínima (ou no zero)."""
    fig = go.Figure()
    nomes = list(series)
    meses = [rotulo_mes(m) for m in series[nomes[0]]["mes"]]
    for i, nome in enumerate(nomes):
        d = series[nome]
        cor = t["cat"][i % len(t["cat"])] if len(nomes) > 1 else t["serie1"]
        fig.add_scatter(
            x=[rotulo_mes(m) for m in d["mes"]], y=d["saldo"], name=nome, mode="lines+markers",
            line=dict(color=cor, width=2),
            marker=dict(color=cor, size=8, line=dict(color=t["superficie"], width=2)),
            hovertemplate="R$ %{y:,.2f}<extra>" + nome + "</extra>",
        )
    fig.add_hline(y=minimo, line=dict(color=t["neutro"], width=1, dash="dash"),
                  annotation_text="reserva mínima" if minimo else "zero", annotation_font_color=t["texto2"])
    fig.update_layout(hovermode="x unified", showlegend=len(nomes) >= 2,
                      legend=dict(orientation="h", y=1.15, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(tickprefix="R$ ", tickformat=",.0f")
    return _base(fig, t, 340)


def fig_fluxo_previsto(resumo: pd.DataFrame, grupos: list[str], t: dict) -> go.Figure:
    """Saídas empilhadas por tipo (cada tipo uma cor fixa) e as receitas como marcadores."""
    meses = [rotulo_mes(m) for m in resumo["mes"]]
    fig = go.Figure()
    usados = [g for g in grupos if resumo[g].abs().sum() > 0]
    for i, g in enumerate(usados):
        fig.add_bar(x=meses, y=resumo[g], name=g, marker=dict(color=t["cat"][i % len(t["cat"])]),
                    hovertemplate="R$ %{y:,.2f}<extra>" + g + "</extra>")
    fig.add_scatter(x=meses, y=resumo["receitas"], name="Receitas", mode="markers",
                    marker=dict(color=t["texto"], size=10, symbol="diamond", line=dict(color=t["superficie"], width=2)),
                    hovertemplate="R$ %{y:,.2f}<extra>Receitas</extra>")
    fig.update_layout(barmode="stack", bargap=0.3, hovermode="x unified",
                      legend=dict(orientation="h", y=-0.2, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(tickprefix="R$ ", tickformat=",.0f")
    return _base(fig, t, 420)


def fig_poupanca(p: pd.DataFrame, t: dict) -> go.Figure:
    """Poupança e reserva de emergência ao longo dos meses (duas séries, legenda visível)."""
    meses = [rotulo_mes(m) for m in p["mes"]]
    fig = go.Figure()
    for coluna, nome, cor in (("poupanca", "Poupança", t["serie1"]), ("reserva", "Reserva de emergência", t["serie2"])):
        fig.add_scatter(x=meses, y=p[coluna], name=nome, mode="lines+markers", line=dict(color=cor, width=2),
                        marker=dict(color=cor, size=8, line=dict(color=t["superficie"], width=2)),
                        hovertemplate="R$ %{y:,.2f}<extra>" + nome + "</extra>")
    fig.update_layout(hovermode="x unified", legend=dict(orientation="h", y=1.15, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(tickprefix="R$ ", tickformat=",.0f", rangemode="tozero")
    return _base(fig, t, 300)


def fig_gastos_origem(g: pd.DataFrame, t: dict) -> go.Figure:
    """Barras horizontais por categoria, empilhadas por origem (cartão e conta); maior no topo."""
    g = g.iloc[::-1]
    fig = go.Figure()
    for origem, cor in (("Cartão", t["serie1"]), ("Conta", t["serie2"])):
        fig.add_bar(
            y=g["categoria"], x=g[origem], name=origem, orientation="h", marker=dict(color=cor),
            hovertemplate="<b>%{y}</b><br>R$ %{x:,.2f}<extra>" + origem + "</extra>",
        )
    fig.add_scatter(  # o total, só como rótulo no fim da barra
        y=g["categoria"], x=g["total"], mode="text", showlegend=False, hoverinfo="skip",
        text=[f" {_reais(v)} · {p:.0%}" for v, p in zip(g["total"], g["pct"])], textposition="middle right",
        textfont=dict(color=t["texto"]),
    )
    fig.update_layout(barmode="stack", bargap=0.35, legend=dict(orientation="h", y=1.04, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(visible=False, range=[0, g["total"].max() * 1.5])
    fig.update_yaxes(showgrid=False, automargin=True)
    return _base(fig, t, max(240, 38 * len(g) + 70))


def fig_gasto_mensal(m: pd.DataFrame, t: dict) -> go.Figure:
    """Colunas por mês, empilhadas por origem, com o total acima."""
    meses = [rotulo_mes(x) for x in m["mes"]]
    fig = go.Figure()
    for origem, cor in (("Cartão", t["serie1"]), ("Conta", t["serie2"])):
        fig.add_bar(x=meses, y=m[origem], name=origem, marker=dict(color=cor),
                    hovertemplate="R$ %{y:,.2f}<extra>" + origem + "</extra>")
    fig.add_scatter(x=meses, y=m["total"], mode="text", showlegend=False, hoverinfo="skip",
                    text=[_reais(v) for v in m["total"]], textposition="top center", textfont=dict(color=t["texto"]))
    fig.update_layout(barmode="stack", bargap=0.3, legend=dict(orientation="h", y=1.15, x=0, font=dict(color=t["texto2"])))
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=meses, showgrid=False)
    fig.update_yaxes(range=[0, max(m["total"].max(), 1) * 1.2], tickprefix="R$ ", tickformat=",.0f")
    return _base(fig, t, 320)

"""Consultas do dashboard (módulo 4). Sem dependência de Streamlit.

Todas as agregações recebem um DataFrame (de `carregar_df`), então são testáveis sem banco.
Definições:
- Total da fatura = soma das compras (valores positivos), igual à validação da importação.
- Pagamentos da fatura anterior ficam de fora; estornos (negativos que não são pagamento)
  aparecem à parte e não entram no total.
- Parcelas: `parcela_total` preenchido. "Novas" = parcela 1; "antigas" = parcela > 1.
- Saldo futuro comprometido = Σ valor × (parcelas restantes), supondo parcelas de valor igual.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlmodel import Session, select

from core.models import Categoria, Transacao

SEM_CATEGORIA = "Sem categoria"
COLUNAS = [
    "id", "mes_fatura", "data_compra", "descricao", "valor", "parcela_atual", "parcela_total",
    "tipo", "pessoa", "cartao", "categoria", "categoria_id", "categoria_pai", "subcategoria",
    "descricao_normalizada",
]


def carregar_df(session: Session) -> pd.DataFrame:
    """Todas as transações, exceto pagamentos, com o nome da categoria resolvido."""
    cats = {c.id: c for c in session.exec(select(Categoria))}
    nomes = {i: c.nome for i, c in cats.items()}

    def raiz(cid: int) -> str:
        """Nome da categoria de topo (sobe pelos pais; protegido contra ciclos)."""
        vistos = set()
        while cats[cid].pai_id in cats and cid not in vistos:
            vistos.add(cid)
            cid = cats[cid].pai_id
        return nomes[cid]

    def sub(cid: int) -> str | None:
        """'Pai › Filha' se a categoria tem pai; senão None."""
        pai = cats[cid].pai_id
        return f"{nomes[pai]} › {nomes[cid]}" if pai in cats else None

    linhas = [
        {
            "id": t.id,
            "mes_fatura": t.mes_fatura,
            "data_compra": t.data_compra,
            "descricao": t.descricao_original,
            "valor": float(t.valor),
            "parcela_atual": t.parcela_atual,
            "parcela_total": t.parcela_total,
            "tipo": t.tipo,
            "pessoa": t.nome or "—",
            "cartao": t.final_cartao or "—",
            "categoria": nomes.get(t.categoria_id, SEM_CATEGORIA) if t.categoria_id else SEM_CATEGORIA,
            "categoria_id": t.categoria_id,
            "categoria_pai": raiz(t.categoria_id) if t.categoria_id else SEM_CATEGORIA,
            "subcategoria": sub(t.categoria_id) if t.categoria_id else None,
            "descricao_normalizada": t.descricao_normalizada,
        }
        for t in session.exec(select(Transacao).where(Transacao.tipo != "pagamento"))
    ]
    return pd.DataFrame(linhas, columns=COLUNAS)


def filtrar(
    df: pd.DataFrame,
    mes: date | None = None,
    categorias: list[str] | None = None,
    pessoas: list[str] | None = None,
    cartoes: list[str] | None = None,
) -> pd.DataFrame:
    """Listas vazias/None = sem filtro naquele campo."""
    if mes is not None:
        df = df[df["mes_fatura"] == mes]
    if categorias:  # escolher uma categoria pai inclui as subcategorias dela
        df = df[df["categoria"].isin(categorias) | df["categoria_pai"].isin(categorias)]
    if pessoas:
        df = df[df["pessoa"].isin(pessoas)]
    if cartoes:
        df = df[df["cartao"].isin(cartoes)]
    return df


def lancamentos_por_categoria(
    df: pd.DataFrame, categoria: str, col_mes: str = "mes_fatura", col_data: str = "data_compra",
    mes: date | None = None,
) -> pd.DataFrame:
    """Lançamentos de uma categoria (a pai inclui as filhas), do mais recente para o mais antigo.

    Serve para os dois lados: na conta, `col_mes="mes"` e `col_data="data"`. `mes=None` = todos."""
    return lancamentos_das_categorias(df, [categoria], col_mes, col_data, mes, mes)


def _meses_entre(de: date, ate: date) -> list[date]:
    k, fim = de.year * 12 + de.month - 1, ate.year * 12 + ate.month - 1
    return [date((n) // 12, n % 12 + 1, 1) for n in range(k, fim + 1)]


def lancamentos_das_categorias(
    df: pd.DataFrame, categorias: list[str], col_mes: str = "mes_fatura", col_data: str = "data_compra",
    de: date | None = None, ate: date | None = None,
) -> pd.DataFrame:
    """Lançamentos de uma ou mais categorias (a pai inclui as filhas) no intervalo de meses, sem repetir
    o lançamento que casa com mais de uma. Do mais recente para o mais antigo."""
    df = df[df["categoria"].isin(categorias) | df["categoria_pai"].isin(categorias)]
    if de is not None:
        df = df[df[col_mes] >= de]
    if ate is not None:
        df = df[df[col_mes] <= ate]
    return df.sort_values([col_data, "id"], ascending=[False, True])


def serie_por_categoria(
    df: pd.DataFrame, categorias: list[str], col_mes: str, de: date, ate: date,
) -> pd.DataFrame:
    """Mês a mês de cada categoria escolhida (e do total, sem repetir lançamentos) entre `de` e `ate`.

    Colunas: mes, categoria, entradas, saidas (positivo), liquido (= entradas − saídas). Mês sem
    lançamento vale zero, e entra na média."""
    meses = _meses_entre(de, ate)
    grupos = {c: df[(df["categoria"] == c) | (df["categoria_pai"] == c)] for c in categorias}
    if len(categorias) > 1:
        grupos["Total"] = df[df["categoria"].isin(categorias) | df["categoria_pai"].isin(categorias)]
    linhas = []
    for nome, g in grupos.items():
        for m in meses:
            v = g.loc[g[col_mes] == m, "valor"]
            entradas, saidas = round(float(v[v > 0].sum()), 2), round(float(-v[v < 0].sum()), 2)
            linhas.append({"mes": m, "categoria": nome, "entradas": entradas, "saidas": saidas,
                           "liquido": round(entradas - saidas, 2)})
    return pd.DataFrame(linhas, columns=["mes", "categoria", "entradas", "saidas", "liquido"])


def medias_por_categoria(serie: pd.DataFrame) -> pd.DataFrame:
    """Total e média mensal de cada categoria (e do total) no intervalo da série."""
    g = serie.groupby("categoria", sort=False)[["entradas", "saidas", "liquido"]]
    soma, media = g.sum().round(2), g.mean().round(2)
    return soma.join(media, lsuffix="_total", rsuffix="_media").reset_index()


def _compras(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["tipo"] == "compra"]


@dataclass(frozen=True)
class Resumo:
    total: float
    avista: float
    parcelas: float
    parcelas_novas: float  # parcela 1 (compras desta fatura)
    parcelas_antigas: float  # parcela > 1 (compras anteriores)
    saldo_futuro: float
    estornos: float
    lancamentos: int


def resumo(df: pd.DataFrame) -> Resumo:
    c = _compras(df)
    parc = c[c["parcela_total"].notna()]
    nova = parc["parcela_atual"] == 1
    restantes = parc["parcela_total"] - parc["parcela_atual"]
    return Resumo(
        total=round(c["valor"].sum(), 2),
        avista=round(c[c["parcela_total"].isna()]["valor"].sum(), 2),
        parcelas=round(parc["valor"].sum(), 2),
        parcelas_novas=round(parc[nova]["valor"].sum(), 2),
        parcelas_antigas=round(parc[~nova]["valor"].sum(), 2),
        saldo_futuro=round((parc["valor"] * restantes).sum(), 2),
        estornos=round(df[df["tipo"] == "estorno"]["valor"].sum(), 2),
        lancamentos=len(c),
    )


def _agrupar(c: pd.DataFrame, coluna: str) -> pd.DataFrame:
    """categoria (rótulo), total, pct — ordenado do maior para o menor, sem limite de linhas."""
    if c.empty:
        return pd.DataFrame(columns=["categoria", "total", "pct"])
    g = c.groupby(coluna, as_index=False)["valor"].sum().rename(columns={coluna: "categoria", "valor": "total"})
    g["pct"] = g["total"] / g["total"].sum()
    return g.sort_values("total", ascending=False, ignore_index=True)


def por_categoria(df: pd.DataFrame) -> pd.DataFrame:
    """Nível em que cada transação foi classificada (pai ou filha), sem agrupar hierarquia."""
    return _agrupar(_compras(df), "categoria")


def por_categoria_pai(df: pd.DataFrame) -> pd.DataFrame:
    """Soma por categoria de topo: as subcategorias entram no total do pai.

    Categorias sem pai contam como elas mesmas; sem categoria fica em 'Sem categoria'.
    """
    return _agrupar(_compras(df), "categoria_pai")


def por_subcategoria(df: pd.DataFrame, pai: str | None = None) -> pd.DataFrame:
    """Soma por subcategoria ('Pai › Filha'), só do que está classificado numa filha.

    `pai` restringe a uma categoria de topo. O que está direto num pai ou sem categoria
    fica de fora; veja `fora_das_subcategorias`.
    """
    c = _compras(df)
    c = c[c["subcategoria"].notna()]
    if pai is not None:
        c = c[c["categoria_pai"] == pai]
    return _agrupar(c, "subcategoria")


def fora_das_subcategorias(df: pd.DataFrame, pai: str | None = None) -> float:
    """Total que não aparece em `por_subcategoria` (para avisar o usuário)."""
    c = _compras(df)
    if pai is not None:
        c = c[c["categoria_pai"] == pai]
    return round(c[c["subcategoria"].isna()]["valor"].sum(), 2)


def pais_com_filhas(df: pd.DataFrame) -> list[str]:
    return sorted(df[df["subcategoria"].notna()]["categoria_pai"].unique())


def evolucao_mensal(df: pd.DataFrame) -> pd.DataFrame:
    """mes_fatura, avista, parcelas, total — um mês por linha, em ordem cronológica.

    Passe um df sem o filtro de mês para ver a série completa.
    """
    c = _compras(df).copy()
    if c.empty:
        return pd.DataFrame(columns=["mes_fatura", "avista", "parcelas", "total"])
    c["grupo"] = c["parcela_total"].notna().map({True: "parcelas", False: "avista"})
    p = c.pivot_table(index="mes_fatura", columns="grupo", values="valor", aggfunc="sum", fill_value=0.0)
    for col in ("avista", "parcelas"):
        if col not in p:
            p[col] = 0.0
    p["total"] = p["avista"] + p["parcelas"]
    return p[["avista", "parcelas", "total"]].round(2).sort_index().reset_index()


NIVEIS_SERIE = ("total", "parcelamento", "pai", "sub")


def _serie_por_nivel(c: pd.DataFrame, nivel: str) -> pd.DataFrame:
    """Adiciona a coluna `serie` (nome da linha) conforme o nível pedido; descarta o que não cabe."""
    if nivel == "total":
        return c.assign(serie="Total")
    if nivel == "parcelamento":
        return c.assign(serie=c["parcela_total"].notna().map({True: "Parcelas", False: "À vista"}))
    if nivel == "pai":
        return c.assign(serie=c["categoria_pai"])
    if nivel == "sub":
        c = c[c["subcategoria"].notna()]
        return c.assign(serie=c["subcategoria"])
    raise ValueError(f"nível inválido: {nivel!r} (use {', '.join(NIVEIS_SERIE)})")


def serie_mensal(df: pd.DataFrame, nivel: str = "total") -> pd.DataFrame:
    """Gasto por mês da fatura, para gráfico de linha: colunas mes_fatura, serie, valor.

    `nivel`: 'total' (uma série), 'parcelamento' (À vista × Parcelas), 'pai' (categoria de
    topo) ou 'sub' (subcategoria 'Pai › Filha'; o que não está numa filha fica de fora).
    Meses sem gasto numa série entram com 0, então a linha não "pula" meses.
    Passe um df sem o filtro de mês para ter a série completa.
    """
    todas = _compras(df)
    meses = sorted(todas["mes_fatura"].unique())
    c = _serie_por_nivel(todas, nivel)
    if c.empty:
        return pd.DataFrame(columns=["mes_fatura", "serie", "valor"])
    g = c.groupby(["mes_fatura", "serie"])["valor"].sum().unstack("serie", fill_value=0.0)
    g = g.reindex(meses, fill_value=0.0)
    longo = g.round(2).reset_index().melt(id_vars="mes_fatura", var_name="serie", value_name="valor")
    return longo.sort_values(["serie", "mes_fatura"], ignore_index=True)


def ranking_series(df: pd.DataFrame, nivel: str) -> list[str]:
    """Séries do nível em ordem de gasto total (maior primeiro). Base da cor estável de cada uma."""
    c = _serie_por_nivel(_compras(df), nivel)
    return list(c.groupby("serie")["valor"].sum().sort_values(ascending=False).index)


def lancamentos_da_categoria(df: pd.DataFrame, nivel: str, rotulo: str) -> pd.DataFrame:
    """Compras que compõem uma barra do gráfico. `nivel`: 'pai' ou 'sub'; `rotulo`: o nome da barra."""
    if nivel not in ("pai", "sub"):
        raise ValueError("nível deve ser 'pai' ou 'sub'")
    coluna = "categoria_pai" if nivel == "pai" else "subcategoria"
    c = _compras(df)
    c = c[c[coluna] == rotulo].sort_values(["data_compra", "valor"], ascending=[False, False])
    parcela = c["parcela_atual"].astype("Int64").astype(str) + "/" + c["parcela_total"].astype("Int64").astype(str)
    return pd.DataFrame(
        {
            "data_compra": c["data_compra"],
            "descricao": c["descricao"],
            "valor": c["valor"],
            "parcela": parcela.where(c["parcela_total"].notna(), ""),
            "categoria": c["categoria"],
            "pessoa": c["pessoa"],
            "cartao": c["cartao"],
        }
    ).reset_index(drop=True)


def _somar_meses(d: date, n: int) -> date:
    k = d.year * 12 + (d.month - 1) + n
    return date(k // 12, k % 12 + 1, 1)


def parcelas_futuras(df: pd.DataFrame) -> pd.DataFrame:
    """Projeção das parcelas ainda por vir, a partir das faturas do df.

    Para cada parcela X de Y com mês de fatura M, projeta valor em M+1 … M+(Y−X).
    Devolve mes, valor, qtd (nº de parcelas) — só meses futuros, em ordem cronológica.
    Use um df de UMA fatura (a selecionada); misturar faturas contaria a mesma compra duas vezes.
    """
    parc = _compras(df)
    parc = parc[parc["parcela_total"].notna()]
    linhas = []
    for r in parc.itertuples():
        for k in range(1, int(r.parcela_total - r.parcela_atual) + 1):
            linhas.append({"mes": _somar_meses(r.mes_fatura, k), "valor": r.valor})
    if not linhas:
        return pd.DataFrame(columns=["mes", "valor", "qtd"])
    g = pd.DataFrame(linhas).groupby("mes").agg(valor=("valor", "sum"), qtd=("valor", "size"))
    g["valor"] = g["valor"].round(2)
    return g.reset_index().sort_values("mes", ignore_index=True)


def parcelas_futuras_por_categoria(df: pd.DataFrame, nivel: str = "pai") -> pd.DataFrame:
    """Como `parcelas_futuras`, mas separado por categoria: colunas mes, serie, valor.

    `nivel`: 'pai' (categoria de topo) ou 'sub' (a subcategoria 'Pai › Filha'; quem não tem
    pai aparece pelo próprio nome). Nenhuma parcela fica de fora, então a soma de cada mês
    é igual à de `parcelas_futuras`. Sem categoria vira 'Sem categoria'.
    """
    if nivel not in ("pai", "sub"):
        raise ValueError("nível deve ser 'pai' ou 'sub'")
    parc = _compras(df)
    parc = parc[parc["parcela_total"].notna()]
    rotulos = parc["categoria_pai"] if nivel == "pai" else parc["subcategoria"].fillna(parc["categoria"])
    linhas = []
    for r, rotulo in zip(parc.itertuples(), rotulos):
        for k in range(1, int(r.parcela_total - r.parcela_atual) + 1):
            linhas.append({"mes": _somar_meses(r.mes_fatura, k), "serie": rotulo, "valor": r.valor})
    if not linhas:
        return pd.DataFrame(columns=["mes", "serie", "valor"])
    g = pd.DataFrame(linhas).groupby(["mes", "serie"], as_index=False)["valor"].sum()
    g["valor"] = g["valor"].round(2)
    return g.sort_values(["mes", "serie"], ignore_index=True)


def lancamentos_da_parcela_futura(
    df: pd.DataFrame, mes: date, nivel: str | None = None, rotulos: list[str] | None = None
) -> pd.DataFrame:
    """Compras parceladas cujas parcelas vencem em `mes` (futuro): o que compõe uma barra.

    Mesma projeção de `parcelas_futuras`: a parcela X de Y de uma fatura F vence em F+1 … F+(Y−X).
    Cada linha traz a parcela que vence naquele mês (ex.: '4/6') e o valor dela. A soma dos valores
    é igual à barra (ou ao trecho da barra, se `nivel` e `rotulos` forem informados).

    - `nivel`: None (todas), 'pai' ou 'sub' (mesmos rótulos de `parcelas_futuras_por_categoria`).
    - `rotulos`: com `nivel`, restringe a esses rótulos (vários servem para o grupo 'Outras').
    Mais valiosas primeiro.
    """
    if nivel not in (None, "pai", "sub"):
        raise ValueError("nível deve ser None, 'pai' ou 'sub'")
    parc = _compras(df)
    parc = parc[parc["parcela_total"].notna()]
    if nivel == "pai":
        rotulo_de = parc["categoria_pai"]
    elif nivel == "sub":
        rotulo_de = parc["subcategoria"].fillna(parc["categoria"])
    else:
        rotulo_de = parc["categoria"]
    linhas = []
    for r, rotulo in zip(parc.itertuples(), rotulo_de):
        k = (mes.year - r.mes_fatura.year) * 12 + (mes.month - r.mes_fatura.month)
        if not 1 <= k <= int(r.parcela_total - r.parcela_atual):
            continue
        if nivel is not None and rotulos is not None and rotulo not in rotulos:
            continue
        linhas.append(
            {
                "data_compra": r.data_compra,
                "descricao": r.descricao,
                "valor": r.valor,
                "parcela": f"{int(r.parcela_atual) + k}/{int(r.parcela_total)}",
                "categoria": r.categoria,
                "pessoa": r.pessoa,
                "cartao": r.cartao,
            }
        )
    colunas = ["data_compra", "descricao", "valor", "parcela", "categoria", "pessoa", "cartao"]
    if not linhas:
        return pd.DataFrame(columns=colunas)
    return pd.DataFrame(linhas, columns=colunas).sort_values(
        ["valor", "descricao"], ascending=[False, True], ignore_index=True
    )


def opcoes_filtro(df: pd.DataFrame) -> dict[str, list]:
    return {
        "meses": sorted(df["mes_fatura"].unique(), reverse=True),
        "categorias": sorted(
            set(df["categoria"]) | set(df["categoria_pai"]), key=lambda n: (n == SEM_CATEGORIA, n.lower())
        ),
        "pessoas": sorted(df["pessoa"].unique()),
        "cartoes": sorted(df["cartao"].unique()),
    }


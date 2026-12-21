"""Gastos de tudo junto: fatura do cartão + saídas da conta corrente. Sem Streamlit.

Não conta nada duas vezes: o pagamento da fatura (na conta) e as transferências entre contas suas
ficam de fora, porque o cartão já detalha as compras e as transferências não são gasto. O mês é o da
fatura (cartão) ou o da data do lançamento (conta): a fatura do mês M sai da conta no mês M.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

ORIGENS = ("Cartão", "Conta")
COLUNAS = ["mes", "data", "origem", "categoria", "categoria_pai", "descricao", "valor", "detalhe"]


def gastos_consolidados(cartao: pd.DataFrame, conta: pd.DataFrame) -> pd.DataFrame:
    """Um registro por gasto, `valor` positivo (estorno do cartão sai negativo e abate)."""
    c = cartao[cartao["tipo"].isin(["compra", "estorno"])] if len(cartao) else cartao
    s = conta[conta["tipo"] == "saida"] if len(conta) else conta
    partes = []
    if len(c):
        partes.append(pd.DataFrame({
            "mes": c["mes_fatura"], "data": c["data_compra"], "origem": "Cartão", "categoria": c["categoria"],
            "categoria_pai": c["categoria_pai"], "descricao": c["descricao"], "valor": c["valor"],
            "detalhe": c["pessoa"],
        }))
    if len(s):
        partes.append(pd.DataFrame({
            "mes": s["mes"], "data": s["data"], "origem": "Conta", "categoria": s["categoria"],
            "categoria_pai": s["categoria_pai"], "descricao": s["descricao"], "valor": -s["valor"],
            "detalhe": s["banco"],
        }))
    if not partes:
        return pd.DataFrame(columns=COLUNAS)
    return pd.concat(partes, ignore_index=True)[COLUNAS]


def meses_do_intervalo(de: date, ate: date) -> list[date]:
    k, fim = de.year * 12 + de.month - 1, ate.year * 12 + ate.month - 1
    return [date(n // 12, n % 12 + 1, 1) for n in range(k, fim + 1)]


def no_intervalo(g: pd.DataFrame, de: date, ate: date, origens=ORIGENS) -> pd.DataFrame:
    return g[(g["mes"] >= de) & (g["mes"] <= ate) & g["origem"].isin(origens)]


def por_categoria(g: pd.DataFrame, n_meses: int, coluna: str = "categoria_pai") -> pd.DataFrame:
    """Total por categoria, separado por origem, e a média mensal (meses sem gasto contam zero)."""
    if g.empty:
        return pd.DataFrame(columns=["categoria", *ORIGENS, "total", "media", "pct"])
    t = g.pivot_table(index=coluna, columns="origem", values="valor", aggfunc="sum", fill_value=0.0)
    for o in ORIGENS:
        if o not in t:
            t[o] = 0.0
    t = t[list(ORIGENS)].round(2)
    t["total"] = t.sum(axis=1).round(2)
    t["media"] = (t["total"] / max(n_meses, 1)).round(2)
    soma = t["total"].sum()
    t["pct"] = t["total"] / soma if soma else 0.0
    return t.sort_values("total", ascending=False).rename_axis("categoria").reset_index()


def por_mes(g: pd.DataFrame, de: date, ate: date) -> pd.DataFrame:
    """Mês a mês entre `de` e `ate`: uma coluna por origem e o total."""
    meses = meses_do_intervalo(de, ate)
    t = g.pivot_table(index="mes", columns="origem", values="valor", aggfunc="sum", fill_value=0.0) if len(g) else pd.DataFrame()
    t = t.reindex(meses, fill_value=0.0)
    for o in ORIGENS:
        if o not in t:
            t[o] = 0.0
    t = t[list(ORIGENS)].round(2)
    t["total"] = t.sum(axis=1).round(2)
    return t.rename_axis("mes").reset_index()


def lancamentos_da_categoria(g: pd.DataFrame, categoria: str, coluna: str = "categoria_pai") -> pd.DataFrame:
    return g[g[coluna] == categoria].sort_values(["data"], ascending=False)

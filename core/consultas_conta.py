"""Consultas do dashboard da conta. Sem dependência de Streamlit.

Regime de caixa: o mês de um lançamento é o mês da data dele (não o mês da fatura do cartão).
Definições (as agregações recebem o DataFrame de `carregar_df_conta`, então são testáveis sem banco):
- Entradas = lançamentos `entrada` + `rendimento`.   Saídas = lançamentos `saida` (valor em módulo).
- Resultado = entradas − saídas.
- `pagamento_fatura` (débito do cartão) e `transferencia` (entre contas do titular) não são
  receita nem despesa: aparecem à parte, fora das somas, para não contar duas vezes.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlmodel import Session, select

from core.models import CategoriaConta, Extrato, FuturoConta, LancamentoConta

SEM_CATEGORIA = "Sem categoria"
NOMES_BANCOS = {"itau": "Itaú", "bradesco": "Bradesco", "bb": "Banco do Brasil"}
TIPOS_ENTRADA = ("entrada", "rendimento")
DIA_SALARIO_ADIANTADO = 23  # salário recebido deste dia em diante é o do mês seguinte
COLUNAS = [
    "id", "mes", "data", "descricao", "valor", "tipo", "meio", "categoria", "categoria_id",
    "categoria_pai", "subcategoria", "descricao_normalizada", "banco",
]
# Prefixo da descrição → meio de pagamento. O primeiro que casar vence.
_MEIOS = (
    ("pix", "Pix"), ("rscss", "Débito (cartão)"), ("pag boleto", "Boleto"), ("pag tit", "Boleto"),
    ("pagto eletron", "Boleto"), ("ted", "TED"), ("transf saldo", "Conta salário"),
    ("compra com cartao", "Débito (cartão)"), ("aplicacao poupanca", "Transferência"),
    ("transferido da poupanca", "Transferência"),
    ("da ", "Débito automático"), ("fatura itau", "Fatura do cartão"), ("tbi", "Transferência"),
)


def meio_de(descricao_normalizada: str) -> str:
    for prefixo, nome in _MEIOS:
        if descricao_normalizada.startswith(prefixo):
            return nome
    return "Outros"


def carregar_df_conta(session: Session) -> pd.DataFrame:
    """Todos os lançamentos da conta, com a categoria resolvida."""
    cats = {c.id: c for c in session.exec(select(CategoriaConta))}
    nomes = {i: c.nome for i, c in cats.items()}

    def raiz(cid: int) -> str:
        vistos = set()
        while cats[cid].pai_id in cats and cid not in vistos:
            vistos.add(cid)
            cid = cats[cid].pai_id
        return nomes[cid]

    def sub(cid: int) -> str | None:
        pai = cats[cid].pai_id
        return f"{nomes[pai]} › {nomes[cid]}" if pai in cats else None

    bancos = dict(session.exec(select(Extrato.id, Extrato.banco)).all())
    linhas = [
        {
            "id": l.id,
            "mes": l.data.replace(day=1),
            "data": l.data,
            "descricao": l.descricao_original,
            "valor": float(l.valor),
            "tipo": l.tipo,
            "meio": meio_de(l.descricao_normalizada),
            "categoria": nomes.get(l.categoria_id, SEM_CATEGORIA) if l.categoria_id else SEM_CATEGORIA,
            "categoria_id": l.categoria_id,
            "categoria_pai": raiz(l.categoria_id) if l.categoria_id else SEM_CATEGORIA,
            "subcategoria": sub(l.categoria_id) if l.categoria_id else None,
            "descricao_normalizada": l.descricao_normalizada,
            "banco": NOMES_BANCOS[bancos[l.extrato_id]],
        }
        for l in session.exec(select(LancamentoConta))
    ]
    return pd.DataFrame(linhas, columns=COLUNAS)


def filtrar(
    df: pd.DataFrame,
    mes: date | None = None,
    categorias: list[str] | None = None,
    meios: list[str] | None = None,
) -> pd.DataFrame:
    """Listas vazias/None = sem filtro. Escolher uma categoria pai inclui as subcategorias."""
    if mes is not None:
        df = df[df["mes"] == mes]
    if categorias:
        df = df[df["categoria"].isin(categorias) | df["categoria_pai"].isin(categorias)]
    if meios:
        df = df[df["meio"].isin(meios)]
    return df


def opcoes_filtro(df: pd.DataFrame) -> dict[str, list]:
    return {
        "meses": sorted(df["mes"].unique(), reverse=True),
        "categorias": sorted(set(df["categoria"]) | set(df["categoria_pai"])),
        "meios": sorted(df["meio"].unique()),
    }


def salarios_no_mes_seguinte(df: pd.DataFrame, dia: int = DIA_SALARIO_ADIANTADO) -> pd.DataFrame:
    """Cópia em que o salário recebido no fim do mês conta no mês seguinte (só muda a coluna `mes`).

    Salário = entrada em categoria "Salário..." (ou na pai) ou `TRANSF SALDO C/SAL`."""
    if df.empty:
        return df
    salario = (
        df["categoria"].str.lower().str.startswith("salário")
        | df["categoria_pai"].str.lower().str.startswith("salário")
        | df["descricao_normalizada"].str.startswith("transf saldo c/sal")
    )
    mover = salario & (df["tipo"] == "entrada") & df["data"].map(lambda d: d.day >= dia)
    saida = df.copy()
    saida.loc[mover, "mes"] = saida.loc[mover, "mes"].map(
        lambda m: date(m.year + m.month // 12, m.month % 12 + 1, 1)
    )
    return saida


def composicao(df: pd.DataFrame, lado: str) -> pd.DataFrame:
    """Os lançamentos que formam o total de entradas (`lado="entrada"`) ou de saídas, por data."""
    itens = _entradas(df) if lado == "entrada" else _saidas(df)
    return itens.sort_values(["data", "id"], ascending=[False, True])


def _entradas(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["tipo"].isin(TIPOS_ENTRADA)]


def _saidas(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["tipo"] == "saida"]


@dataclass(frozen=True)
class Resumo:
    entradas: float
    saidas: float  # em módulo (positivo)
    resultado: float
    pago_fatura: float  # em módulo; fora das somas
    transferencias: float  # líquido (+ recebido − enviado); fora das somas
    lancamentos: int


def resumo(df: pd.DataFrame) -> Resumo:
    e, s = _entradas(df)["valor"].sum(), -_saidas(df)["valor"].sum() + 0.0  # sem saídas daria -0,00
    return Resumo(
        entradas=round(e, 2),
        saidas=round(s, 2),
        resultado=round(e - s, 2),
        pago_fatura=round(-df[df["tipo"] == "pagamento_fatura"]["valor"].sum(), 2),
        transferencias=round(df[df["tipo"] == "transferencia"]["valor"].sum(), 2),
        lancamentos=len(_entradas(df)) + len(_saidas(df)),
    )


def _agrupar(c: pd.DataFrame, coluna: str) -> pd.DataFrame:
    g = c.groupby(coluna)["valor"].sum().abs().sort_values(ascending=False).reset_index()
    g.columns = ["categoria", "total"]
    g["total"] = g["total"].round(2)
    g["pct"] = g["total"] / g["total"].sum() if g["total"].sum() else 0.0
    return g


def por_categoria(df: pd.DataFrame, tipo: str = "saida", nivel: str = "categoria_pai") -> pd.DataFrame:
    """Total por categoria (colunas categoria, total, pct), maior primeiro. `tipo`: saida | entrada."""
    return _agrupar(_saidas(df) if tipo == "saida" else _entradas(df), nivel)


def por_meio(df: pd.DataFrame) -> pd.DataFrame:
    """Saídas por meio de pagamento (Pix, débito, boleto...), maior primeiro."""
    return _agrupar(_saidas(df), "meio")


def evolucao_mensal(df: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por mês: mes, entradas, saidas, resultado (ordem cronológica)."""
    linhas = []
    for m in sorted(df["mes"].unique()):
        r = resumo(df[df["mes"] == m])
        linhas.append({"mes": m, "entradas": r.entradas, "saidas": r.saidas, "resultado": r.resultado})
    return pd.DataFrame(linhas, columns=["mes", "entradas", "saidas", "resultado"])


def maiores_saidas(df: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    s = _saidas(df).assign(valor_abs=lambda d: -d["valor"]).sort_values("valor_abs", ascending=False)
    return s.head(n)


def mes_parcial(mes: date, ultimo_dia_do_extrato: date) -> bool:
    """O extrato termina antes do fim do mês: os totais desse mês ainda vão mudar."""
    fim = date(mes.year, mes.month, calendar.monthrange(mes.year, mes.month)[1])
    return ultimo_dia_do_extrato < fim


def chave_conta(e: Extrato) -> tuple:
    return (e.banco, e.agencia, e.conta)


def extratos_por_conta(session: Session) -> dict[tuple, list[Extrato]]:
    """Extratos agrupados por conta, cada grupo do mais antigo para o mais recente."""
    contas: dict[tuple, list[Extrato]] = {}
    for e in session.exec(select(Extrato).order_by(Extrato.periodo_inicio, Extrato.id)):
        contas.setdefault(chave_conta(e), []).append(e)
    return contas


def mais_recente(extratos: list[Extrato]) -> Extrato:
    return max(extratos, key=lambda e: (e.periodo_fim, e.id))


def ultimo_dia_coberto(session: Session) -> date | None:
    """Até onde **todas** as contas têm extrato (a conta mais atrasada manda)."""
    return min((mais_recente(g).periodo_fim for g in extratos_por_conta(session).values()), default=None)


def saldo_diario(session: Session) -> pd.DataFrame:
    """Saldo somado das contas ao fim de cada dia com movimento (colunas data, saldo).

    Cada conta parte do saldo inicial do seu extrato mais antigo e acumula os seus lançamentos; fora
    do período coberto vale o último saldo conhecido. Só é confiável se os extratos formam um
    histórico contínuo: devolve vazio quando o saldo recalculado de alguma conta não bate com o do
    extrato mais recente dela (buraco entre extratos)."""
    vazio = pd.DataFrame(columns=["data", "saldo"])
    contas = extratos_por_conta(session)
    conta_do_extrato = {e.id: chave for chave, g in contas.items() for e in g}
    por_dia: dict[tuple, dict[date, float]] = {chave: {} for chave in contas}
    for extrato_id, d, v in session.exec(
        select(LancamentoConta.extrato_id, LancamentoConta.data, LancamentoConta.valor)
    ):
        dias = por_dia[conta_do_extrato[extrato_id]]
        dias[d] = dias.get(d, 0.0) + float(v)
    datas = sorted({d for dias in por_dia.values() for d in dias})
    if not datas:
        return vazio
    total = [0.0] * len(datas)
    for chave, extratos in contas.items():
        saldo = float(extratos[0].saldo_inicial)
        for i, d in enumerate(datas):
            saldo += por_dia[chave].get(d, 0.0)
            total[i] += saldo
        if abs(saldo - float(mais_recente(extratos).saldo_final)) > 0.005:
            return vazio
    return pd.DataFrame({"data": datas, "saldo": [round(x, 2) for x in total]})


@dataclass(frozen=True)
class Agendado:
    data: date
    descricao: str
    valor: float  # negativo = saída agendada


def proximos_agendamentos(session: Session) -> list[Agendado]:
    """Agendamentos do extrato mais recente de cada conta que ainda não viraram lançamento.

    O Itaú lista como "futuro" também o débito do dia que já aparece nos lançamentos (ex.: o boleto
    de hoje); esses são descartados quando existe um lançamento de mesma data e valor no extrato.
    Ordem cronológica."""
    ids = [mais_recente(g).id for g in extratos_por_conta(session).values()]
    ja_realizados = {
        (d, float(v)) for d, v in session.exec(select(LancamentoConta.data, LancamentoConta.valor))
    }
    futuros = session.exec(select(FuturoConta).where(FuturoConta.extrato_id.in_(ids)).order_by(FuturoConta.data, FuturoConta.id))
    return [
        Agendado(f.data, f.descricao_original, float(f.valor))
        for f in futuros
        if (f.data, float(f.valor)) not in ja_realizados
    ]

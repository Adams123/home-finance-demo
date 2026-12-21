"""Motor da previsão de balanço futuro. Função pura: sem banco e sem Streamlit.

Modelo (mês a mês, regime de caixa):
- Receitas esperadas: fixas (vigência) e eventuais (um mês).
- Gastos da conta: categorias **recorrentes** (último valor do histórico, ou o valor que você fixar)
  e categorias de **média** (média ou mediana dos meses completos da janela escolhida).
- Cartão: a fatura do mês M sai da conta no mês M. Se a fatura do mês foi importada, vale o total
  dela. Se não, mas você informou o total da fatura em aberto, vale o informado. Senão: parcelas já garantidas (da última fatura importada) + categorias do cartão
  (recorrentes e médias, só compras à vista, porque as parceladas já estão nas parcelas) + opcionalmente
  "novos parcelamentos" (média do que costuma ser parcelado a cada mês).
- Cenários ligados: gastos/receitas extras, à vista na conta ou parcelados nas faturas seguintes.
- Poupança e reserva: saldo mais recente + aportes planejados (+ rendimento). Por padrão o aporte
  sai do saldo da conta.

A conta não conta o `pagamento_fatura` (o cartão é projetado do lado do cartão): não há dupla contagem.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from statistics import mean, median

import pandas as pd

PAPEIS = ("recorrente", "media", "ignorar")
METODOS = ("media", "mediana")


def somar_meses(d: date, n: int) -> date:
    k = d.year * 12 + (d.month - 1) + n
    return date(k // 12, k % 12 + 1, 1)


@dataclass(frozen=True)
class Receita:
    nome: str
    valor: float
    mes_inicio: date
    mes_fim: date | None = None
    eventual: bool = False

    def vale_em(self, mes: date) -> bool:
        if self.eventual:
            return mes == self.mes_inicio
        return mes >= self.mes_inicio and (self.mes_fim is None or mes <= self.mes_fim)


@dataclass(frozen=True)
class Premissa:
    """Papel de um grupo de categorias. `categoria_ids` já vem sem as filhas de outra premissa."""

    origem: str  # conta | cartao
    rotulo: str
    categoria_ids: frozenset[int]
    papel: str
    valor_override: float | None = None


@dataclass(frozen=True)
class ItemCenario:
    cenario: str
    descricao: str
    tipo: str  # gasto | receita
    valor: float  # total
    mes: date  # mês do gasto à vista ou da 1ª parcela
    pagamento: str = "conta"  # conta | cartao
    parcelas: int = 1


@dataclass(frozen=True)
class Parametros:
    horizonte: int = 12
    janela_meses: int | None = None  # None = toda a base
    metodo: str = "media"
    incluir_novos_parcelamentos: bool = False
    descontar_aportes: bool = True
    reserva_minima: float = 0.0
    aporte_poupanca: float = 0.0
    aporte_reserva: float = 0.0
    rendimento_poupanca: float = 0.0  # % ao mês
    rendimento_reserva: float = 0.0  # % ao mês


@dataclass
class DadosPrevisao:
    primeiro_mes: date  # primeiro mês projetado
    saldo_inicial: float  # saldo da conta no fim do mês anterior a `primeiro_mes`
    # saídas da conta por categoria: colunas mes, categoria_id, valor (positivo)
    hist_conta: pd.DataFrame
    meses_conta: list[date]  # meses completos do extrato
    # compras do cartão: mes, categoria_id, valor, parcela_atual, parcela_total
    hist_cartao: pd.DataFrame
    meses_cartao: list[date]  # meses de fatura importados
    # parcelas da última fatura importada: mes_fatura, valor, parcela_atual, parcela_total
    parcelas_base: pd.DataFrame
    faturas_conhecidas: dict[date, float] = field(default_factory=dict)  # mês → total da fatura
    receitas: list[Receita] = field(default_factory=list)
    premissas: list[Premissa] = field(default_factory=list)
    cenarios: list[ItemCenario] = field(default_factory=list)  # só os ligados
    poupanca_atual: float = 0.0
    reserva_atual: float = 0.0
    aportes: dict[date, tuple[float | None, float | None]] = field(default_factory=dict)  # mês → (poup, reserva)
    faturas_informadas: dict[date, float] = field(default_factory=dict)  # fatura em aberto: mês → total


COLUNAS_DETALHE = ["mes", "grupo", "item", "valor"]  # valor com sinal: receita +, gasto −
G_RECEITAS = "Receitas"
G_RECORRENTES = "Recorrentes (conta)"
G_MEDIAS = "Médias (conta)"
G_FATURA = "Cartão: fatura importada"
G_INFORMADA = "Cartão: fatura em aberto (informada)"
G_PARCELAS = "Cartão: parcelas garantidas"
G_CARTAO_MEDIAS = "Cartão: médias e recorrentes"
G_NOVOS = "Cartão: novos parcelamentos"
G_CENARIOS = "Cenários"
G_APORTES = "Aportes (poupança e reserva)"
GRUPOS_GASTO = [G_RECORRENTES, G_MEDIAS, G_FATURA, G_INFORMADA, G_PARCELAS, G_CARTAO_MEDIAS, G_NOVOS, G_CENARIOS, G_APORTES]


@dataclass
class Previsao:
    meses: list[date]
    detalhe: pd.DataFrame  # mes, grupo, item, valor
    resumo: pd.DataFrame  # mes, receitas, gastos, resultado, saldo (+ uma coluna por grupo)
    poupanca: pd.DataFrame  # mes, poupanca, reserva, total
    avisos: list[str] = field(default_factory=list)


# ---- histórico ---------------------------------------------------------------------------------


def janela(meses: list[date], n: int | None) -> list[date]:
    """Os últimos n meses (n=None: todos), em ordem cronológica."""
    ordenados = sorted(meses)
    return ordenados if not n else ordenados[-n:]


def _totais_mensais(hist: pd.DataFrame, ids: frozenset[int], meses: list[date]) -> list[float]:
    """Total do grupo de categorias em cada mês da lista (0 nos meses sem gasto)."""
    if hist.empty:
        return [0.0] * len(meses)
    sel = hist[hist["categoria_id"].isin(ids)]
    por_mes = sel.groupby("mes")["valor"].sum()
    return [float(por_mes.get(m, 0.0)) for m in meses]


def valor_medio(hist: pd.DataFrame, ids: frozenset[int], meses: list[date], metodo: str) -> float:
    totais = _totais_mensais(hist, ids, meses)
    if not totais:
        return 0.0
    return float(median(totais) if metodo == "mediana" else mean(totais))


def valor_recorrente(hist: pd.DataFrame, ids: frozenset[int], meses: list[date]) -> float:
    """Total do último mês completo em que o grupo teve movimento (0 se nunca teve)."""
    for m, total in reversed(list(zip(meses, _totais_mensais(hist, ids, meses)))):
        if total:
            return total
    return 0.0


def valor_da_premissa(p: Premissa, d: DadosPrevisao, par: Parametros) -> float:
    if p.papel == "ignorar":
        return 0.0
    if p.valor_override is not None:
        return float(p.valor_override)
    if p.origem == "conta":
        hist, base = d.hist_conta, sorted(d.meses_conta)
    else:
        hist = d.hist_cartao
        hist = hist[hist["parcela_total"].isna()] if not hist.empty else hist  # só à vista
        base = sorted(d.meses_cartao)
    if p.papel == "recorrente":
        # o mês em andamento também vale: se o aluguel já foi pago este mês, esse é o valor mais recente
        if p.origem == "conta" and d.primeiro_mes not in base:
            base = base + [d.primeiro_mes]
        return valor_recorrente(hist, p.categoria_ids, base)
    return valor_medio(hist, p.categoria_ids, janela(base, par.janela_meses), par.metodo)


def parcelas_garantidas(parcelas_base: pd.DataFrame, mes: date) -> tuple[float, int]:
    """Valor e quantidade de parcelas, da última fatura importada, que caem em `mes`."""
    if parcelas_base is None or parcelas_base.empty:
        return 0.0, 0
    total, qtd = 0.0, 0
    for r in parcelas_base.itertuples():
        k = (mes.year - r.mes_fatura.year) * 12 + (mes.month - r.mes_fatura.month)
        if 1 <= k <= int(r.parcela_total - r.parcela_atual):
            total += float(r.valor)
            qtd += 1
    return round(total, 2), qtd


def novos_parcelamentos(d: DadosPrevisao, par: Parametros) -> tuple[float, int]:
    """(valor médio por mês das parcelas 1, duração média em meses) no período da janela."""
    h = d.hist_cartao
    if h.empty:
        return 0.0, 1
    meses = janela(d.meses_cartao, par.janela_meses)
    novas = h[(h["parcela_atual"] == 1) & h["parcela_total"].notna() & h["mes"].isin(meses)]
    if novas.empty or not meses:
        return 0.0, 1
    p1 = float(novas["valor"].sum()) / len(meses)
    duracao = float((novas["parcela_total"] * novas["valor"]).sum() / novas["valor"].sum())
    return p1, max(2, round(duracao))


# ---- projeção ----------------------------------------------------------------------------------


def aporte_do_mes(d: DadosPrevisao, par: Parametros, mes: date) -> tuple[float, float]:
    ov = d.aportes.get(mes, (None, None))
    return (
        par.aporte_poupanca if ov[0] is None else float(ov[0]),
        par.aporte_reserva if ov[1] is None else float(ov[1]),
    )


def projetar(d: DadosPrevisao, par: Parametros) -> Previsao:
    meses = [somar_meses(d.primeiro_mes, i) for i in range(par.horizonte)]
    linhas: list[tuple[date, str, str, float]] = []
    avisos: list[str] = []

    valores = {id(p): valor_da_premissa(p, d, par) for p in d.premissas}
    p1, duracao = novos_parcelamentos(d, par) if par.incluir_novos_parcelamentos else (0.0, 1)
    # índice do mês contando só os meses sem fatura importada (para empilhar os novos parcelamentos)
    idx_sem_fatura = 0

    for mes in meses:
        for r in d.receitas:
            if r.vale_em(mes):
                linhas.append((mes, G_RECEITAS, r.nome, r.valor))

        for p in d.premissas:
            if p.origem != "conta" or p.papel == "ignorar":
                continue
            v = valores[id(p)]
            if v:
                grupo = G_RECORRENTES if p.papel == "recorrente" else G_MEDIAS
                linhas.append((mes, grupo, p.rotulo, -v))

        if mes in d.faturas_conhecidas:
            linhas.append((mes, G_FATURA, f"Fatura {mes:%m/%Y}", -d.faturas_conhecidas[mes]))
        elif mes in d.faturas_informadas:
            # o total já inclui parcelas e compras: substitui a estimativa do mês
            linhas.append((mes, G_INFORMADA, f"Fatura {mes:%m/%Y} em aberto", -d.faturas_informadas[mes]))
            idx_sem_fatura += 1
        else:
            garantidas, qtd = parcelas_garantidas(d.parcelas_base, mes)
            if garantidas:
                linhas.append((mes, G_PARCELAS, f"{qtd} parcelas já contratadas", -garantidas))
            for p in d.premissas:
                if p.origem == "cartao" and p.papel != "ignorar":
                    v = valores[id(p)]
                    if v:
                        linhas.append((mes, G_CARTAO_MEDIAS, p.rotulo, -v))
            if par.incluir_novos_parcelamentos and p1:
                empilhados = 1 + min(idx_sem_fatura, duracao - 1)
                linhas.append((mes, G_NOVOS, f"~{empilhados} meses de novas compras parceladas", -p1 * empilhados))
            idx_sem_fatura += 1

        for it in d.cenarios:
            if it.tipo == "receita":
                if it.mes == mes:
                    linhas.append((mes, G_RECEITAS, f"{it.cenario}: {it.descricao}", it.valor))
                continue
            if it.pagamento == "cartao":
                n = max(1, it.parcelas)
                if 0 <= (mes.year - it.mes.year) * 12 + (mes.month - it.mes.month) < n:
                    linhas.append((mes, G_CENARIOS, f"{it.cenario}: {it.descricao} ({_parcela_n(it, mes)}/{n})", -it.valor / n))
            elif it.mes == mes:
                linhas.append((mes, G_CENARIOS, f"{it.cenario}: {it.descricao}", -it.valor))

        ap, ar = aporte_do_mes(d, par, mes)
        if par.descontar_aportes:
            if ap:
                linhas.append((mes, G_APORTES, "Poupança", -ap))
            if ar:
                linhas.append((mes, G_APORTES, "Reserva de emergência", -ar))

    detalhe = pd.DataFrame(linhas, columns=COLUNAS_DETALHE)
    return Previsao(meses, detalhe, _resumo(detalhe, meses, d.saldo_inicial), _poupanca(d, par, meses), avisos)


def _parcela_n(it: ItemCenario, mes: date) -> int:
    return (mes.year - it.mes.year) * 12 + (mes.month - it.mes.month) + 1


def _resumo(detalhe: pd.DataFrame, meses: list[date], saldo_inicial: float) -> pd.DataFrame:
    linhas, saldo = [], saldo_inicial
    for mes in meses:
        d = detalhe[detalhe["mes"] == mes]
        por_grupo = d.groupby("grupo")["valor"].sum()
        receitas = float(por_grupo.get(G_RECEITAS, 0.0))
        linha = {"mes": mes, "receitas": round(receitas, 2)}
        for g in GRUPOS_GASTO:
            linha[g] = round(-float(por_grupo.get(g, 0.0)), 2)
        gastos = sum(linha[g] for g in GRUPOS_GASTO)
        linha["gastos"] = round(gastos, 2)
        linha["resultado"] = round(receitas - gastos, 2)
        saldo = round(saldo + linha["resultado"], 2)
        linha["saldo"] = saldo
        linhas.append(linha)
    return pd.DataFrame(linhas)


def _poupanca(d: DadosPrevisao, par: Parametros, meses: list[date]) -> pd.DataFrame:
    p, r, linhas = d.poupanca_atual, d.reserva_atual, []
    for mes in meses:
        ap, ar = aporte_do_mes(d, par, mes)
        p = p * (1 + par.rendimento_poupanca / 100) + ap
        r = r * (1 + par.rendimento_reserva / 100) + ar
        linhas.append({"mes": mes, "poupanca": round(p, 2), "reserva": round(r, 2), "total": round(p + r, 2)})
    return pd.DataFrame(linhas, columns=["mes", "poupanca", "reserva", "total"])


def primeiro_mes_negativo(resumo: pd.DataFrame, minimo: float = 0.0) -> date | None:
    """Primeiro mês em que o saldo fica abaixo de `minimo` (None se nunca)."""
    abaixo = resumo[resumo["saldo"] < minimo]
    return None if abaixo.empty else abaixo["mes"].iloc[0]


# ---- teste retroativo --------------------------------------------------------------------------


def backtest(d: DadosPrevisao, par: Parametros, meses: int = 3) -> pd.DataFrame:
    """Refaz a previsão de meses passados usando só o que se sabia antes deles e compara com o real.

    Colunas: mes, conta_previsto, conta_real, cartao_previsto, cartao_real.
    - Conta: só as categorias que entram na previsão (recorrentes e médias). Real = o que elas gastaram.
    - Cartão: previsto = parcelas garantidas + categorias do cartão (+ novos parcelamentos, se ligados);
      real = total da fatura. A fatura inclui categorias marcadas para ignorar, então o real costuma
      ser maior quando há compras pontuais.
    Só entram meses com pelo menos um mês de histórico anterior.
    """
    alvos = sorted(set(d.meses_conta) | set(d.faturas_conhecidas))[-meses:]
    ids_conta = set().union(*[p.categoria_ids for p in d.premissas if p.origem == "conta" and p.papel != "ignorar"])         if any(p.origem == "conta" and p.papel != "ignorar" for p in d.premissas) else set()
    linhas = []
    for t in alvos:
        antes_c = [m for m in d.meses_conta if m < t]
        antes_k = [m for m in d.meses_cartao if m < t]
        hc, hk = d.hist_conta, d.hist_cartao
        passado = DadosPrevisao(
            primeiro_mes=t, saldo_inicial=0.0,
            hist_conta=hc[hc["mes"] < t] if not hc.empty else hc, meses_conta=antes_c,
            hist_cartao=hk[hk["mes"] < t] if not hk.empty else hk, meses_cartao=antes_k,
            parcelas_base=_parcelas_ate(hk, somar_meses(t, -1)),
            premissas=d.premissas,
        )
        p = projetar(passado, Parametros(
            horizonte=1, janela_meses=par.janela_meses, metodo=par.metodo,
            incluir_novos_parcelamentos=par.incluir_novos_parcelamentos, descontar_aportes=False))
        r = p.resumo.iloc[0]
        conta_real = float(d.hist_conta[(d.hist_conta["mes"] == t) & d.hist_conta["categoria_id"].isin(ids_conta)]["valor"].sum())             if not d.hist_conta.empty else 0.0
        previsto_conta = float(r[G_RECORRENTES] + r[G_MEDIAS])
        previsto_cartao = float(r[G_PARCELAS] + r[G_CARTAO_MEDIAS] + r[G_NOVOS])
        tem_conta, tem_cartao = bool(antes_c) and t in d.meses_conta, bool(antes_k) and t in d.faturas_conhecidas
        if not (tem_conta or tem_cartao):
            continue
        linhas.append({
            "mes": t,
            "conta_previsto": round(previsto_conta, 2) if tem_conta else None,
            "conta_real": round(conta_real, 2) if tem_conta else None,
            "cartao_previsto": round(previsto_cartao, 2) if tem_cartao else None,
            "cartao_real": round(d.faturas_conhecidas[t], 2) if tem_cartao else None,
        })
    return pd.DataFrame(linhas, columns=["mes", "conta_previsto", "conta_real", "cartao_previsto", "cartao_real"])


def _parcelas_ate(hist_cartao: pd.DataFrame, mes_fatura: date) -> pd.DataFrame:
    """As parcelas (com parcelas por vir) da fatura de `mes_fatura`, como a última fatura de então."""
    cols = ["mes_fatura", "valor", "parcela_atual", "parcela_total"]
    if hist_cartao.empty:
        return pd.DataFrame(columns=cols)
    h = hist_cartao[(hist_cartao["mes"] == mes_fatura) & hist_cartao["parcela_total"].notna()]
    h = h[h["parcela_atual"] < h["parcela_total"]]
    return pd.DataFrame({"mes_fatura": h["mes"], "valor": h["valor"],
                         "parcela_atual": h["parcela_atual"], "parcela_total": h["parcela_total"]}, columns=cols)

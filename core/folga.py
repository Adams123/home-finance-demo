"""Quanto dá para guardar hoje sem faltar dinheiro para a fatura e as contas. Sem Streamlit.

Parte do saldo somado das contas e percorre, em ordem de data, o que ainda vai entrar e sair até a
data escolhida. O que pode sair hoje é o **menor saldo** desse caminho menos a folga: assim um
salário que cai antes de uma conta a cobre, e um que cai depois não.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

from sqlmodel import Session, select

from core.consultas_conta import extratos_por_conta, mais_recente
from core.models import CategoriaConta, LancamentoConta
from core.planejamento import primeiro_dia
from core.previsao import (
    G_CARTAO_MEDIAS, G_CENARIOS, G_FATURA, G_INFORMADA, G_NOVOS, G_PARCELAS,
    DadosPrevisao, Parametros, projetar, somar_meses, valor_da_premissa,
)

GRUPOS_FATURA = (G_FATURA, G_INFORMADA, G_PARCELAS, G_CARTAO_MEDIAS, G_NOVOS)


@dataclass(frozen=True)
class Movimento:
    data: date
    descricao: str
    valor: float  # + entrada, - saída


@dataclass(frozen=True)
class Folga:
    pode_guardar: float
    menor_saldo: float
    data_menor: date | None  # None = o ponto mais apertado é o saldo de hoje
    saldo_final: float
    falta: float  # quanto falta para cobrir as contas com a folga (0 se não falta)
    saldos: list[float]  # saldo depois de cada movimento, na ordem de `ordenar`


def ordenar(movimentos: list[Movimento]) -> list[Movimento]:
    """Por data; no mesmo dia as saídas primeiro (pior caso)."""
    return sorted(movimentos, key=lambda m: (m.data, m.valor))


def calcular(saldo: float, movimentos: list[Movimento], margem: float = 0.0) -> Folga:
    atual, menor, quando, saldos = saldo, saldo, None, []
    for m in ordenar(movimentos):
        atual = round(atual + m.valor, 2)
        saldos.append(atual)
        if atual < menor:
            menor, quando = atual, m.data
    livre = round(menor - margem, 2)
    return Folga(max(livre, 0.0), round(menor, 2), quando, atual, max(-livre, 0.0), saldos)


def _no_mes(mes: date, dia: int) -> date:
    return mes.replace(day=min(dia, calendar.monthrange(mes.year, mes.month)[1]))


def movimentos_previstos(
    dados: DadosPrevisao, par: Parametros, hoje: date, fim: date,
    dias_usuais: dict[int, int], dia_salario: int = 27, dia_fatura: int = 7,
    ja_recebido: dict[str, float] | None = None,
) -> list[Movimento]:
    """Entradas e saídas esperadas depois de hoje até `fim`, a partir da configuração do Planejamento.

    `dias_usuais`: categoria da conta → dia do mês do último pagamento. `ja_recebido`: nome da receita →
    quanto dela já caiu no mês atual (adiantamento); só o restante entra."""
    meses, m = [], primeiro_dia(hoje)
    while m <= fim:
        meses.append(m)
        m = somar_meses(m, 1)
    horizonte = max(1, (meses[-1].year - dados.primeiro_mes.year) * 12 + meses[-1].month - dados.primeiro_mes.month + 1)
    detalhe = projetar(dados, Parametros(**{**par.__dict__, "horizonte": horizonte, "descontar_aportes": False})).detalhe
    saida: list[Movimento] = []
    for mes in meses:
        # receitas: só as que ainda vão cair (a de hoje já está no saldo)
        quando = _no_mes(mes, dia_salario)
        if hoje < quando <= fim:
            for r in dados.receitas:
                if not r.vale_em(mes):
                    continue
                pago = (ja_recebido or {}).get(r.nome, 0.0) if mes == meses[0] else 0.0
                resta = round(r.valor - pago, 2)
                if resta > 0:
                    saida.append(Movimento(quando, f"{r.nome} (restante)" if pago else r.nome, resta))

        # fatura do cartão: vence no dia_fatura; vencida = já paga
        quando = _no_mes(mes, dia_fatura)
        do_mes = detalhe[detalhe["mes"] == mes]
        if hoje <= quando <= fim:
            total = -float(do_mes[do_mes["grupo"].isin(GRUPOS_FATURA)]["valor"].sum())
            origem = "importada" if mes in dados.faturas_conhecidas else (
                "em aberto" if mes in dados.faturas_informadas else "estimada")
            if total:
                saida.append(Movimento(quando, f"Fatura {mes:%m/%Y} ({origem})", -round(total, 2)))
        if hoje <= quando <= fim:
            saida += [Movimento(quando, x.item, x.valor) for x in do_mes[do_mes["grupo"] == G_CENARIOS].itertuples()]

        # contas: categorias recorrentes e de média; no mês atual só o que ainda não foi pago
        for p in dados.premissas:
            if p.origem != "conta" or p.papel == "ignorar":
                continue
            valor = valor_da_premissa(p, dados, par)
            dia = max((dias_usuais.get(c, 1) for c in p.categoria_ids), default=1) if p.papel == "recorrente" else 1
            quando = _no_mes(mes, dia)
            if mes == meses[0]:
                h = dados.hist_conta
                pago = 0.0 if h.empty else float(h[(h["mes"] == mes) & h["categoria_id"].isin(p.categoria_ids)]["valor"].sum())
                valor, quando = valor - pago, max(quando, hoje)
            if round(valor, 2) > 0 and hoje <= quando <= fim:
                saida.append(Movimento(quando, p.rotulo, -round(valor, 2)))
    return ordenar(saida)


@dataclass(frozen=True)
class SaldoConta:
    banco: str
    conta: str | None
    saldo: float
    ate: date


def saldos_das_contas(session: Session) -> list[SaldoConta]:
    """Saldo do extrato mais recente de cada conta."""
    recentes = [mais_recente(g) for g in extratos_por_conta(session).values()]
    return [SaldoConta(e.banco, e.conta, float(e.saldo_final), e.periodo_fim) for e in sorted(recentes, key=lambda e: e.banco)]


def dias_usuais(session: Session) -> dict[int, int]:
    """Categoria da conta → dia do mês do pagamento mais recente."""
    q = select(LancamentoConta.categoria_id, LancamentoConta.data).where(LancamentoConta.tipo == "saida")
    ultimo: dict[int, date] = {}
    for cat, d in session.exec(q):
        if cat is not None and (cat not in ultimo or d > ultimo[cat]):
            ultimo[cat] = d
    return {c: d.day for c, d in ultimo.items()}


@dataclass(frozen=True)
class Deposito:
    id: int
    data: date
    valor: float
    descricao: str


def depositos_do_mes(session: Session, mes: date) -> dict[str, list[Deposito]]:
    """Entradas do mês por nome de categoria (minúsculo), para abater das receitas de mesmo nome."""
    q = (
        select(CategoriaConta.nome, LancamentoConta)
        .join(LancamentoConta, LancamentoConta.categoria_id == CategoriaConta.id)
        .where(LancamentoConta.tipo == "entrada", LancamentoConta.data >= primeiro_dia(mes),
               LancamentoConta.data < somar_meses(primeiro_dia(mes), 1))
        .order_by(LancamentoConta.data, LancamentoConta.id)
    )
    saida: dict[str, list[Deposito]] = {}
    for nome, l in session.exec(q).all():
        saida.setdefault(nome.casefold(), []).append(Deposito(l.id, l.data, float(l.valor), l.descricao_original))
    return saida


def adiantamento(depositos: list[Deposito], salario: float) -> list[Deposito]:
    """Palpite inicial do que já caiu do salário: o primeiro depósito relevante do mês (20% ou mais),
    para não zerar o salário quando há outro depósito grande (13º, bônus) na mesma categoria."""
    return next(([d] for d in depositos if d.valor >= 0.2 * salario), [])

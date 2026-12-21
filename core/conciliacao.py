"""Conciliação entre o extrato da conta e as faturas do cartão. Sem dependência de Streamlit.

Cada débito `pagamento_fatura` do extrato deve corresponder a uma fatura:
1. de mesmo valor que o total dela; ou
2. quando o Itaú descontou um crédito (estorno) no pagamento, o total pago difere do total da
   fatura. Nesse caso o valor debitado aparece como "Pagamento Debito Automatico" na fatura do mês
   seguinte, e é por essa linha que casamos (a fatura paga é a do mês anterior à dela).
Pagamento sem fatura importada = falta importar a fatura daquele mês.
Fatura com vencimento dentro do período coberto pelo extrato e sem pagamento correspondente =
pode não ter sido paga (ou foi paga por outro meio).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlmodel import Session, select

from core.models import Extrato, Importacao, LancamentoConta, Transacao


@dataclass(frozen=True)
class Pagamento:
    data: date
    valor: Decimal  # positivo
    fatura_mes: date | None  # mês de referência da fatura paga; None = não foi possível identificar
    fatura_importada: bool = True  # False: identificada pelo mês seguinte, mas a fatura não foi importada


@dataclass(frozen=True)
class FaturaSemPagamento:
    mes: date
    vencimento: date | None
    valor: Decimal


@dataclass(frozen=True)
class Conciliacao:
    pagamentos: list[Pagamento]
    faturas_sem_pagamento: list[FaturaSemPagamento]


def _mes_anterior(d: date) -> date:
    return date(d.year - 1, 12, 1) if d.month == 1 else date(d.year, d.month - 1, 1)


def conciliar(session: Session) -> Conciliacao:
    pagos = list(
        session.exec(
            select(LancamentoConta).where(LancamentoConta.tipo == "pagamento_fatura").order_by(LancamentoConta.data)
        )
    )
    todas = list(session.exec(select(Importacao).order_by(Importacao.mes_referencia)))
    livres = {f.id: f for f in todas}
    pagamentos_da_fatura: dict[int, set[Decimal]] = {}
    for t in session.exec(select(Transacao).where(Transacao.tipo == "pagamento")):
        pagamentos_da_fatura.setdefault(t.importacao_id, set()).add(-Decimal(str(t.valor)))
    pagamentos: list[Pagamento] = []
    for p in pagos:
        valor = -Decimal(str(p.valor))
        # entre as faturas de mesmo valor, a de vencimento (ou mês) mais perto da data do pagamento
        casada = min(
            (f for f in livres.values() if Decimal(str(f.valor_total)) == valor),
            key=lambda f: abs(((f.vencimento or f.mes_referencia) - p.data).days),
            default=None,
        )
        if casada:
            del livres[casada.id]
            pagamentos.append(Pagamento(p.data, valor, casada.mes_referencia))
            continue
        # com crédito descontado: acha a linha de pagamento na fatura seguinte
        seguinte = next(
            (i for i in todas if valor in pagamentos_da_fatura.get(i.id, ())), None
        )
        if seguinte is None:
            pagamentos.append(Pagamento(p.data, valor, None, False))
            continue
        mes_pago = _mes_anterior(seguinte.mes_referencia)
        anterior = next((i for i in todas if i.mes_referencia == mes_pago), None)
        if anterior:
            livres.pop(anterior.id, None)
        pagamentos.append(Pagamento(p.data, valor, mes_pago, anterior is not None))

    extratos = list(session.exec(select(Extrato)))
    inicio = min((e.periodo_inicio for e in extratos), default=None)
    fim = max((e.periodo_fim for e in extratos), default=None)
    sem_pagamento = [
        FaturaSemPagamento(f.mes_referencia, f.vencimento, Decimal(str(f.valor_total)))
        for f in livres.values()
        if f.vencimento and inicio and fim and inicio <= f.vencimento <= fim
    ]
    return Conciliacao(pagamentos, sorted(sem_pagamento, key=lambda x: x.mes))

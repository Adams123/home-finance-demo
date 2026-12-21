"""Transferências entre contas do titular e do cônjuge, de qualquer banco para qualquer banco. Sem
Streamlit.

Com um banco só, um Pix recebido do titular ou do cônjuge é salário. Com os dois importados, o mesmo
dinheiro aparece como saída de uma conta e entrada na outra: o par vira `transferencia` e sai das
somas de receita e despesa (o salário é contado onde ele entrou de fora). Toda transferência recebe
a categoria "Transferências".
"""

from __future__ import annotations

from sqlmodel import Session, select

from core.categorias import ORIGEM_MANUAL
from core.models import CategoriaConta, Extrato, LancamentoConta
from core.titulares import nomeia_titular

# Descrições que identificam o titular ou o cônjuge como a outra parte: Itaú ("pix transf beatriz")
# e Banco do Brasil ("pix - recebido beatriz lima"). O Bradesco não informa o nome.
# Os nomes vêm de `core.titulares`.
# Descrições sem o nome da outra parte (Bradesco).
_SEM_NOME = ("pix enviado", "pix recebido", "ted-transf")
TOLERANCIA_DIAS = 3  # quando um lado nomeia o titular; sem nome nenhum, só a mesma data
CATEGORIA = "Transferências"
ORIGEM_TRANSFERENCIA = "transferencia"  # origem_categoria dada por este módulo


def marcar_transferencias(session: Session) -> int:
    """Casa pares (mesmo valor com sinal oposto, contas diferentes) e marca os dois lados. Nenhum
    dos lados pode nomear outra pessoa. Se um nomeia o titular/cônjuge, as datas podem diferir em
    até `TOLERANCIA_DIAS` (fim de semana); senão, precisam ser iguais. Idempotente; não faz commit.

    Categoria dada por regra é removida; a manual fica."""
    bancos = dict(session.exec(select(Extrato.id, Extrato.banco)).all())
    candidatos = list(
        session.exec(
            select(LancamentoConta)
            .where(LancamentoConta.tipo.in_(("entrada", "saida")))
            .order_by(LancamentoConta.data, LancamentoConta.id)
        )
    )
    conta = lambda l: (bancos[l.extrato_id], l.conta)
    nomeia = lambda l: nomeia_titular(l.descricao_normalizada)
    candidatos = [l for l in candidatos if nomeia(l) or l.descricao_normalizada.startswith(_SEM_NOME)]
    usados: set[int] = set()
    pares = 0
    # Quem nomeia o titular escolhe o par primeiro: é a evidência mais forte.
    for a in sorted(candidatos, key=lambda l: not nomeia(l)):
        if a.id in usados:
            continue
        b = min(
            (
                x for x in candidatos
                if x.id not in usados
                and conta(x) != conta(a)
                and x.valor == -a.valor
                and abs((x.data - a.data).days) <= (TOLERANCIA_DIAS if nomeia(a) or nomeia(x) else 0)
            ),
            key=lambda x: abs((x.data - a.data).days),
            default=None,
        )
        if b is None:
            continue
        for l in (a, b):
            usados.add(l.id)
            l.tipo = "transferencia"
            if (l.origem_categoria or "").startswith("regra:"):
                l.categoria_id = l.origem_categoria = None
            session.add(l)
        pares += 1
    return pares


def categorizar_transferencias(session: Session) -> int:
    """Dá a categoria "Transferências" a tudo do tipo `transferencia` que não foi classificado à
    mão. Se a categoria foi renomeada, continua usando a mesma. Não faz commit."""
    itens = list(session.exec(select(LancamentoConta).where(LancamentoConta.tipo == "transferencia")))
    faltam = [l for l in itens if l.origem_categoria not in (ORIGEM_MANUAL, ORIGEM_TRANSFERENCIA)]
    if not faltam:
        return 0
    cat_id = next((l.categoria_id for l in itens if l.origem_categoria == ORIGEM_TRANSFERENCIA), None)
    if cat_id is None:
        cat = session.exec(select(CategoriaConta).where(CategoriaConta.nome == CATEGORIA)).first()
        if cat is None:
            cat = CategoriaConta(nome=CATEGORIA)
            session.add(cat)
            session.flush()
        cat_id = cat.id
    for l in faltam:
        l.categoria_id, l.origem_categoria = cat_id, ORIGEM_TRANSFERENCIA
        session.add(l)
    return len(faltam)

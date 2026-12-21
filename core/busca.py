"""Busca livre de transações por texto (usada na página de Sugestões). Sem dependência de Streamlit."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from sqlmodel import Session, select

from core.escopo import CARTAO, Escopo
from core.parser import _sem_acento

LIMITE_PADRAO = 300


def normalizar_busca(texto: str) -> str:
    """minúsculas, sem acento, espaços colapsados e sem espaços ao redor de '*'."""
    t = re.sub(r"\s+", " ", _sem_acento(texto).lower()).strip()
    return re.sub(r"\s*\*\s*", "*", t)


def _como_valor(termo: str) -> Decimal | None:
    """'22,45' / '22.45' / '1.234,56' / 'r$ 22,45' -> Decimal; qualquer outra coisa -> None."""
    t = termo.lower().replace("r$", "").strip()
    if not re.fullmatch(r"-?\d[\d.,]*", t):
        return None
    if "," in t:  # formato brasileiro: o ponto é milhar
        t = t.replace(".", "").replace(",", ".")
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def casa_busca(termos: list[str], descricao_original: str, descricao_normalizada: str, valor) -> bool:
    """Todos os termos precisam casar (E). Um termo casa se aparece na descrição, ou, quando é
    um número, se for igual ao valor do lançamento (em módulo)."""
    texto = normalizar_busca(descricao_original) + " " + normalizar_busca(descricao_normalizada)
    v = abs(Decimal(str(valor)))
    for termo in termos:
        if termo in texto:
            continue
        numero = _como_valor(termo)
        if numero is not None and abs(numero) == v:
            continue
        return False
    return True


def buscar_transacoes(
    session: Session,
    termo: str,
    apenas_sem_categoria: bool = False,
    limite: int = LIMITE_PADRAO,
    escopo: Escopo = CARTAO,
) -> tuple[list, int]:
    """Busca transações (exceto pagamentos da fatura) cujo texto contém todas as palavras de `termo`.

    Ignora maiúsculas, acentos e espaços ao redor de '*'. Um número no termo (ex.: 22,45) também
    casa pelo valor do lançamento. Devolve (primeiros `limite` resultados, total encontrado),
    com os mais recentes primeiro. Termo vazio devolve ([], 0).
    """
    termos = [t for t in normalizar_busca(termo).replace("r$", " ").split() if t]  # "R$ 22,45" -> "22,45"
    if not termos:
        return [], 0
    q = select(escopo.Item).where(escopo.classificavel())
    if apenas_sem_categoria:
        q = q.where(escopo.Item.categoria_id == None)  # noqa: E711
    q = q.order_by(escopo.data.desc(), escopo.Item.id)
    achadas = [
        t for t in session.exec(q)
        if casa_busca(termos, t.descricao_original, t.descricao_normalizada, t.valor)
    ]
    return achadas[:limite], len(achadas)

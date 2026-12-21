"""Motor de regras de classificação (módulo 3). Sem dependência de Streamlit.

Convenções:
- Uma regra pode ter também uma condição de valor (`valor_min` / `valor_max`, inclusivos): só casa
  se o texto casar E o valor da transação estiver na faixa. Valor exato = min igual a max.
- Regras casam contra `descricao_normalizada` (minúsculas, sem acento, sem cidade/país no fim),
  sempre sem diferenciar maiúsculas. Nunca por igualdade exata.
- Espaços ao redor de '*' são ignorados: 'Dl *Google' e 'dl*google' são o mesmo texto.
- Prioridade: menor número = mais prioritária; empate resolve pelo id (a mais antiga).
- Classificação manual nunca é sobrescrita (origem_categoria == 'manual').
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import or_
from sqlmodel import Session, select

from core.categorias import ORIGEM_MANUAL
from core.escopo import CARTAO, Escopo
from core.models import Categoria, Regra, Transacao

TIPOS_MATCH = ("contem", "comeca_com", "regex")
PREFIXO_ORIGEM = "regra:"


class RegraInvalida(ValueError):
    """Regra rejeitada (padrão vazio, regex inválida, tipo desconhecido, categoria inativa...)."""


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _colar_asteriscos(t: str) -> str:
    return re.sub(r"\s*\*\s*", "*", t)


def _texto_alvo(descricao_normalizada: str) -> str:
    return _colar_asteriscos(descricao_normalizada.lower())


def _padrao_literal(padrao: str) -> str:
    return _colar_asteriscos(_sem_acento(padrao).lower().strip())


def _valor_ok(regra: Regra, valor) -> bool:
    if regra.valor_min is None and regra.valor_max is None:
        return True
    if valor is None:  # regra com condição de valor não casa sem saber o valor
        return False
    v = Decimal(str(valor))
    return (regra.valor_min is None or v >= Decimal(str(regra.valor_min))) and (
        regra.valor_max is None or v <= Decimal(str(regra.valor_max))
    )


def casa(regra: Regra, descricao_normalizada: str, valor=None) -> bool:
    """True se a regra casa com a transação (ignora o campo `ativa`).

    Precisa casar o texto e, se a regra tiver condição de valor, o `valor` informado.
    """
    if not _valor_ok(regra, valor):
        return False
    alvo = _texto_alvo(descricao_normalizada)
    if regra.tipo_match == "regex":
        return re.search(regra.padrao, alvo, re.IGNORECASE) is not None
    padrao = _padrao_literal(regra.padrao)
    if regra.tipo_match == "comeca_com":
        return alvo.startswith(padrao)
    return padrao in alvo


def _centavos(v, nome: str) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as e:
        raise RegraInvalida(f"{nome} inválido: {v!r}.") from e


def _validar_valores(valor_min, valor_max) -> tuple[Decimal | None, Decimal | None]:
    lo, hi = _centavos(valor_min, "Valor mínimo"), _centavos(valor_max, "Valor máximo")
    if lo is not None and hi is not None and lo > hi:
        raise RegraInvalida(f"O valor mínimo (R$ {lo}) é maior que o máximo (R$ {hi}).")
    return lo, hi


def descrever_valor(regra: Regra) -> str:
    """Texto curto da condição de valor, para tabelas: '', 'R$ 22,45', 'R$ 10,00 a R$ 30,00'..."""
    def brl(v) -> str:
        return f"R$ {Decimal(str(v)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    lo, hi = regra.valor_min, regra.valor_max
    if lo is None and hi is None:
        return ""
    if lo is not None and hi is not None:
        return brl(lo) if Decimal(str(lo)) == Decimal(str(hi)) else f"{brl(lo)} a {brl(hi)}"
    return f"a partir de {brl(lo)}" if lo is not None else f"até {brl(hi)}"


def descrever_origem(item, regras: dict[int, Regra], categorias: dict[int, str]) -> str:
    """De onde vem a categoria atual de um lançamento: 'ifd* → Alimentação', ou '' se não tem."""
    if item.categoria_id is None:
        return ""
    categoria = categorias.get(item.categoria_id, "?")
    origem = item.origem_categoria or ""
    if not origem.startswith(PREFIXO_ORIGEM):
        return f"manual → {categoria}"
    regra = regras.get(int(origem.removeprefix(PREFIXO_ORIGEM)))
    if regra is None:
        return f"regra removida → {categoria}"
    valor = descrever_valor(regra)
    return f"{regra.padrao}{f' · {valor}' if valor else ''} → {categoria}"


def filtrar_regras(regras: Iterable, categorias: dict[int, str], termo: str) -> list:
    """Regras cujo padrão ou categoria contém o termo (ignora maiúsculas e acentos)."""
    t = _padrao_literal(termo or "")
    return [
        r for r in regras
        if t in _padrao_literal(r.padrao) or t in _padrao_literal(categorias.get(r.categoria_id, ""))
    ]


def _validar(padrao: str, tipo_match: str) -> str:
    padrao = (padrao or "").strip()
    if not padrao:
        raise RegraInvalida("O padrão da regra não pode ser vazio.")
    if tipo_match not in TIPOS_MATCH:
        raise RegraInvalida(f"Tipo de match inválido: {tipo_match!r} (use {', '.join(TIPOS_MATCH)}).")
    if tipo_match == "regex":
        try:
            re.compile(padrao)
        except re.error as e:
            raise RegraInvalida(f"Regex inválida: {e}") from e
    return padrao


def _categoria_ativa(escopo: Escopo, session: Session, categoria_id: int) -> Categoria:
    cat = session.get(escopo.Categoria, categoria_id)
    if cat is None:
        raise RegraInvalida(f"Categoria {categoria_id} não existe.")
    if not cat.ativa:
        raise RegraInvalida(f"A categoria '{cat.nome}' está desativada.")
    return cat


def _obter(escopo: Escopo, session: Session, regra_id: int) -> Regra:
    regra = session.get(escopo.Regra, regra_id)
    if regra is None:
        raise RegraInvalida(f"Regra {regra_id} não existe.")
    return regra


def criar_regra(
    session: Session,
    padrao: str,
    categoria_id: int,
    tipo_match: str = "contem",
    prioridade: int = 100,
    valor_min=None,
    valor_max=None,
    escopo: Escopo = CARTAO,
) -> Regra:
    padrao = _validar(padrao, tipo_match)
    lo, hi = _validar_valores(valor_min, valor_max)
    _categoria_ativa(escopo, session, categoria_id)
    regra = escopo.Regra(
        padrao=padrao, tipo_match=tipo_match, categoria_id=categoria_id, prioridade=prioridade,
        valor_min=lo, valor_max=hi,
    )
    session.add(regra)
    session.commit()
    session.refresh(regra)
    return regra


_NAO_INFORMADO = object()  # distingue "não mexer no valor" de "remover o limite" (None)


def editar_regra(
    session: Session,
    regra_id: int,
    *,
    padrao: str | None = None,
    tipo_match: str | None = None,
    categoria_id: int | None = None,
    prioridade: int | None = None,
    valor_min=_NAO_INFORMADO,
    valor_max=_NAO_INFORMADO,
    escopo: Escopo = CARTAO,
) -> Regra:
    """Edita os campos informados. Não reaplica sozinha: use `aplicar_regras`.

    `valor_min` / `valor_max`: omitidos = não muda; `None` = remove o limite.
    """
    regra = _obter(escopo, session, regra_id)
    lo, hi = _validar_valores(
        regra.valor_min if valor_min is _NAO_INFORMADO else valor_min,
        regra.valor_max if valor_max is _NAO_INFORMADO else valor_max,
    )
    regra.valor_min, regra.valor_max = lo, hi
    novo_padrao = _validar(padrao if padrao is not None else regra.padrao,
                           tipo_match if tipo_match is not None else regra.tipo_match)
    if categoria_id is not None and categoria_id != regra.categoria_id:
        _categoria_ativa(escopo, session, categoria_id)
        regra.categoria_id = categoria_id
    regra.padrao = novo_padrao
    if tipo_match is not None:
        regra.tipo_match = tipo_match
    if prioridade is not None:
        regra.prioridade = prioridade
    session.add(regra)
    session.commit()
    return regra


def excluir_regra(session: Session, regra_id: int, escopo: Escopo = CARTAO) -> None:
    """Apaga a regra. Os lançamentos que ela classificou mantêm a categoria até alguém reaplicar
    com reavaliação (aí passam para outra regra que case ou voltam para "Sem categoria")."""
    session.delete(_obter(escopo, session, regra_id))
    session.commit()


def listar_regras(session: Session, apenas_ativas: bool = False, escopo: Escopo = CARTAO) -> list[Regra]:
    q = select(escopo.Regra).order_by(escopo.Regra.prioridade, escopo.Regra.id)
    if apenas_ativas:
        q = q.where(escopo.Regra.ativa == True)  # noqa: E712
    return list(session.exec(q))


def _nao_manual(escopo: Escopo):
    # NULL != 'manual' é NULL em SQL, então a checagem de nulo precisa ser explícita.
    return or_(escopo.Item.origem_categoria.is_(None), escopo.Item.origem_categoria != ORIGEM_MANUAL)


def _regras_efetivas(escopo: Escopo, session: Session) -> list[Regra]:
    """Regras ativas, na ordem de precedência, cuja categoria existe e está ativa."""
    ativas = {c.id for c in session.exec(select(escopo.Categoria).where(escopo.Categoria.ativa == True))}  # noqa: E712
    return [r for r in listar_regras(session, apenas_ativas=True, escopo=escopo) if r.categoria_id in ativas]


def _primeira_que_casa(regras: list[Regra], descricao_normalizada: str, valor=None) -> Regra | None:
    return next((r for r in regras if casa(r, descricao_normalizada, valor)), None)


@dataclass(frozen=True)
class ResultadoAplicacao:
    avaliadas: int
    classificadas: int  # ficaram com categoria por uma regra
    limpas: int  # perderam a categoria porque nenhuma regra casa mais (só ao reavaliar)


def aplicar_regras(
    session: Session,
    transacoes: Iterable[Transacao] | None = None,
    reavaliar_regras: bool = False,
    commit: bool = True,
    escopo: Escopo = CARTAO,
) -> ResultadoAplicacao:
    """Aplica as regras às transações sem categoria (retroativo) ou às informadas.

    - Transações com origem 'manual' nunca são tocadas.
    - `reavaliar_regras=True` também reavalia as já classificadas por regra ('regra:<id>'):
      útil depois de editar, priorizar ou remover regras. As que deixarem de casar
      voltam para "Sem categoria".
    """
    if transacoes is None:
        transacoes = session.exec(select(escopo.Item).where(_nao_manual(escopo)))
    regras = _regras_efetivas(escopo, session)
    avaliadas = classificadas = limpas = 0
    for t in transacoes:
        if t.origem_categoria == ORIGEM_MANUAL or t.tipo in escopo.tipos_fora:
            continue
        por_regra = (t.origem_categoria or "").startswith(PREFIXO_ORIGEM)
        if t.categoria_id is not None and not (reavaliar_regras and por_regra):
            continue
        avaliadas += 1
        regra = _primeira_que_casa(regras, t.descricao_normalizada, t.valor)
        if regra is not None:
            t.categoria_id = regra.categoria_id
            t.origem_categoria = f"{PREFIXO_ORIGEM}{regra.id}"
            classificadas += 1
        elif t.categoria_id is not None:  # classificada por regra que não casa mais
            t.categoria_id = None
            t.origem_categoria = None
            limpas += 1
        session.add(t)
    if commit:
        session.commit()
    return ResultadoAplicacao(avaliadas, classificadas, limpas)


def previsualizar(
    session: Session,
    padrao: str,
    tipo_match: str = "contem",
    limite: int = 20,
    valor_min=None,
    valor_max=None,
    escopo: Escopo = CARTAO,
) -> tuple[int, list[Transacao]]:
    """Quantas transações não-manuais a regra casaria, mais uma amostra (para a UI)."""
    padrao = _validar(padrao, tipo_match)
    lo, hi = _validar_valores(valor_min, valor_max)
    teste = escopo.Regra(padrao=padrao, tipo_match=tipo_match, categoria_id=0, valor_min=lo, valor_max=hi)
    candidatas = session.exec(
        select(escopo.Item)
        .where(_nao_manual(escopo))
        .where(escopo.classificavel())
        .order_by(escopo.data.desc())
    )
    casadas = [t for t in candidatas if casa(teste, t.descricao_normalizada, t.valor)]
    return len(casadas), casadas[:limite]

"""Categorias e classificação manual (módulo 2). Sem dependência de Streamlit."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

from sqlalchemy import func
from sqlmodel import Session, select

from core.escopo import CARTAO, Escopo
from core.models import Categoria, Regra, Transacao

ORIGEM_MANUAL = "manual"


class CategoriaInvalida(ValueError):
    """Operação de categoria rejeitada (nome duplicado, pai inválido, inativa...)."""


def _limpar_nome(nome: str) -> str:
    nome = (nome or "").strip()
    if not nome:
        raise CategoriaInvalida("O nome da categoria não pode ser vazio.")
    return nome


def _existe_nome(escopo: Escopo, session: Session, nome: str, ignorar_id: int | None = None) -> bool:
    q = select(escopo.Categoria.id).where(func.lower(escopo.Categoria.nome) == nome.lower())
    if ignorar_id is not None:
        q = q.where(escopo.Categoria.id != ignorar_id)
    return session.exec(q).first() is not None


def _obter(escopo: Escopo, session: Session, categoria_id: int) -> Categoria:
    cat = session.get(escopo.Categoria, categoria_id)
    if cat is None:
        raise CategoriaInvalida(f"Categoria {categoria_id} não existe.")
    return cat


def listar_categorias(session: Session, apenas_ativas: bool = False, escopo: Escopo = CARTAO) -> list[Categoria]:
    q = select(escopo.Categoria).order_by(func.lower(escopo.Categoria.nome))
    if apenas_ativas:
        q = q.where(escopo.Categoria.ativa == True)  # noqa: E712
    return list(session.exec(q))


def criar_categoria(
    session: Session, nome: str, cor: str | None = None, pai_id: int | None = None,
    escopo: Escopo = CARTAO,
) -> Categoria:
    nome = _limpar_nome(nome)
    if _existe_nome(escopo, session, nome):
        raise CategoriaInvalida(f"Já existe uma categoria chamada '{nome}'.")
    if pai_id is not None:
        _obter(escopo, session, pai_id)
    cat = escopo.Categoria(nome=nome, cor=cor, pai_id=pai_id)
    session.add(cat)
    session.commit()
    session.refresh(cat)
    return cat


def renomear_categoria(session: Session, categoria_id: int, novo_nome: str, escopo: Escopo = CARTAO) -> Categoria:
    cat = _obter(escopo, session, categoria_id)
    novo_nome = _limpar_nome(novo_nome)
    if _existe_nome(escopo, session, novo_nome, ignorar_id=categoria_id):
        raise CategoriaInvalida(f"Já existe uma categoria chamada '{novo_nome}'.")
    cat.nome = novo_nome
    session.add(cat)
    session.commit()
    return cat


def definir_pai(session: Session, categoria_id: int, pai_id: int | None, escopo: Escopo = CARTAO) -> Categoria:
    """Muda a categoria pai (None = categoria de topo). Impede ciclos."""
    cat = _obter(escopo, session, categoria_id)
    if pai_id is not None:
        _obter(escopo, session, pai_id)
        atual = pai_id
        while atual is not None:  # sobe a partir do novo pai; se achar `cat`, haveria ciclo
            if atual == categoria_id:
                raise CategoriaInvalida(
                    "Uma categoria não pode ser filha dela mesma nem de uma de suas subcategorias."
                )
            atual = session.get(escopo.Categoria, atual).pai_id
    cat.pai_id = pai_id
    session.add(cat)
    session.commit()
    return cat


def alterar_cor(session: Session, categoria_id: int, cor: str | None, escopo: Escopo = CARTAO) -> Categoria:
    cat = _obter(escopo, session, categoria_id)
    cat.cor = cor
    session.add(cat)
    session.commit()
    return cat


def definir_ativa(session: Session, categoria_id: int, ativa: bool, escopo: Escopo = CARTAO) -> Categoria:
    """Desativar esconde a categoria das listas de escolha; transações já classificadas mantêm."""
    cat = _obter(escopo, session, categoria_id)
    cat.ativa = ativa
    session.add(cat)
    session.commit()
    return cat


def mesclar_categorias(session: Session, origem_id: int, destino_id: int, escopo: Escopo = CARTAO) -> Categoria:
    """Move transações, regras e subcategorias de `origem` para `destino` e remove `origem`."""
    if origem_id == destino_id:
        raise CategoriaInvalida("Origem e destino da mesclagem são a mesma categoria.")
    origem = _obter(escopo, session, origem_id)
    destino = _obter(escopo, session, destino_id)

    for t in session.exec(select(escopo.Item).where(escopo.Item.categoria_id == origem_id)):
        t.categoria_id = destino_id  # origem_categoria (manual / regra:<id>) é preservada
        session.add(t)
    for r in session.exec(select(escopo.Regra).where(escopo.Regra.categoria_id == origem_id)):
        r.categoria_id = destino_id
        session.add(r)
    for filha in session.exec(select(escopo.Categoria).where(escopo.Categoria.pai_id == origem_id)):
        filha.pai_id = None if filha.id == destino_id else destino_id
        session.add(filha)
    if destino.pai_id == origem_id:
        destino.pai_id = origem.pai_id
        session.add(destino)
    session.flush()
    session.delete(origem)
    session.commit()
    return destino


def classificar_manual(
    session: Session, transacao_ids: Iterable[int], categoria_id: int | None,
    escopo: Escopo = CARTAO,
) -> int:
    """Define a categoria à mão (origem 'manual', nunca sobrescrita por regra).

    `categoria_id=None` volta a transação para "Sem categoria". Devolve quantas mudaram.
    """
    if categoria_id is not None:
        cat = _obter(escopo, session, categoria_id)
        if not cat.ativa:
            raise CategoriaInvalida(f"A categoria '{cat.nome}' está desativada.")
    ids = list(transacao_ids)
    if not ids:
        return 0
    mudou = 0
    for t in session.exec(select(escopo.Item).where(escopo.Item.id.in_(ids))):
        t.categoria_id = categoria_id
        t.origem_categoria = ORIGEM_MANUAL if categoria_id is not None else None
        session.add(t)
        mudou += 1
    session.commit()
    return mudou


def sugerir_padrao(descricao_normalizada: str) -> str:
    """Sugere um padrão de regra editável a partir da descrição normalizada.

    Com prefixo de adquirente ('ifd*', 'mp*', 'dl*'), sugere só o prefixo; senão, as duas
    primeiras palavras sem números. Ex.: 'ifd*pizza salada' -> 'ifd*';
    'hortifruti bom preco' -> 'hortifruti bom'.
    """
    t = descricao_normalizada.strip()
    m = re.match(r"^([a-z]{2,10}\s?\*)", t)
    if m:
        return m.group(1).replace(" ", "")
    palavras = [p for p in re.split(r"\s+", t) if p and not p.isdigit()]
    return " ".join(palavras[:2]) if palavras else t


def listar_meses_fatura(session: Session) -> list[date]:
    q = select(Transacao.mes_fatura).distinct().order_by(Transacao.mes_fatura.desc())
    return list(session.exec(q))


def listar_transacoes(
    session: Session,
    mes_fatura: date | None = None,
    apenas_sem_categoria: bool = False,
    incluir_pagamentos: bool = False,
) -> list[Transacao]:
    q = select(Transacao).order_by(Transacao.data_compra.desc(), Transacao.id)
    if mes_fatura is not None:
        q = q.where(Transacao.mes_fatura == mes_fatura)
    if apenas_sem_categoria:
        q = q.where(Transacao.categoria_id == None)  # noqa: E711
    if not incluir_pagamentos:
        q = q.where(Transacao.tipo != "pagamento")
    return list(session.exec(q))

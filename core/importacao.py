"""Importação da fatura: valida, deduplica e grava."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlmodel import Session, func, select

from core.models import Importacao, Transacao
from core.parser import Fatura, Lancamento, parse_fatura
from core.regras import aplicar_regras


class TotalNaoConfere(ValueError):
    """A soma dos lançamentos positivos difere do valor total da fatura."""


@dataclass(frozen=True)
class ResultadoImportacao:
    importacao_id: int | None
    mes_referencia: object
    lidas: int
    inseridas: int
    ignoradas_duplicadas: int
    arquivo_ja_importado: bool = False
    classificadas_por_regra: int = 0


def hash_arquivo(conteudo: bytes) -> str:
    return hashlib.sha256(conteudo).hexdigest()


def hashes_dedup(fatura: Fatura) -> list[str]:
    """Um hash por lançamento, na ordem do arquivo.

    A chave inclui mês da fatura e parcela (a mesma compra parcelada aparece em várias faturas).
    Lançamentos idênticos na mesma fatura (ex.: duas corridas iguais no mesmo dia) recebem um
    índice de ocorrência, então continuam distintos — e a reimportação gera os mesmos hashes.
    """
    vistos: Counter[tuple] = Counter()
    saida = []
    for l in fatura.lancamentos:
        base = _chave(fatura, l)
        vistos[base] += 1
        bruto = "|".join(map(str, (*base, vistos[base])))
        saida.append(hashlib.sha256(bruto.encode()).hexdigest())
    return saida


def _chave(fatura: Fatura, l: Lancamento) -> tuple:
    return (
        fatura.mes_referencia.isoformat(),
        l.final_cartao,
        l.data_compra.isoformat(),
        l.descricao_normalizada,
        str(l.valor),
        l.parcela_atual,
        l.parcela_total,
    )


def importar_fatura(
    session: Session, conteudo: bytes, nome_arquivo: str
) -> ResultadoImportacao:
    """Importa o xlsx. Idempotente: reimportar não duplica nada.

    Levanta FaturaInvalida (formato) ou TotalNaoConfere (validação) sem gravar nada.
    """
    h_arq = hash_arquivo(conteudo)
    existente = session.exec(select(Importacao).where(Importacao.hash_arquivo == h_arq)).first()
    if existente:
        return ResultadoImportacao(
            existente.id, existente.mes_referencia, 0, 0, 0, arquivo_ja_importado=True
        )

    fatura = parse_fatura(conteudo)
    if not fatura.total_confere:
        raise TotalNaoConfere(
            f"Soma dos lançamentos positivos (R$ {fatura.soma_positivos}) "
            f"difere do total da fatura (R$ {fatura.valor_total}), mesmo considerando "
            f"estornos de R$ {fatura.soma_estornos}."
        )

    hashes = hashes_dedup(fatura)
    ja_existem = set(
        session.exec(select(Transacao.hash_dedup).where(Transacao.hash_dedup.in_(hashes)))
    )

    imp = Importacao(
        arquivo=Path(nome_arquivo).name,
        hash_arquivo=h_arq,
        final_cartao=fatura.final_cartao,
        mes_referencia=fatura.mes_referencia,
        vencimento=fatura.vencimento,
        valor_total=fatura.valor_total,
    )
    session.add(imp)
    session.flush()

    novas = 0
    criadas: list[Transacao] = []
    for l, h in zip(fatura.lancamentos, hashes):
        if h in ja_existem:
            continue
        t = (
            Transacao(
                importacao_id=imp.id,
                mes_fatura=fatura.mes_referencia,
                data_compra=l.data_compra,
                descricao_original=l.descricao_original,
                descricao_normalizada=l.descricao_normalizada,
                valor=l.valor,
                parcela_atual=l.parcela_atual,
                parcela_total=l.parcela_total,
                tipo=l.tipo,
                titularidade=l.titularidade,
                nome=l.nome,
                tipo_cartao=l.tipo_cartao,
                final_cartao=l.final_cartao,
                hash_dedup=h,
            )
        )
        session.add(t)
        criadas.append(t)
        novas += 1
    # Regras valem para as transações futuras: classifica o que acabou de entrar.
    aplicadas = aplicar_regras(session, criadas, commit=False)
    session.commit()
    return ResultadoImportacao(
        imp.id,
        fatura.mes_referencia,
        len(fatura.lancamentos),
        novas,
        len(fatura.lancamentos) - novas,
        classificadas_por_regra=aplicadas.classificadas,
    )


@dataclass(frozen=True)
class FaturaImportada:
    importacao_id: int
    mes_referencia: date  # sempre dia 1 do mês da fatura
    vencimento: date | None
    valor_total: Decimal
    arquivo: str
    importado_em: datetime
    lancamentos: int  # lançamentos gravados a partir deste arquivo


def listar_importacoes(session: Session) -> list[FaturaImportada]:
    """Faturas já importadas, da mais recente para a mais antiga."""
    q = (
        select(Importacao, func.count(Transacao.id))
        .join(Transacao, Transacao.importacao_id == Importacao.id, isouter=True)
        .group_by(Importacao.id)
        .order_by(Importacao.mes_referencia.desc(), Importacao.id.desc())
    )
    return [
        FaturaImportada(
            i.id, i.mes_referencia, i.vencimento, i.valor_total, i.arquivo, i.importado_em, n
        )
        for i, n in session.exec(q)
    ]


def meses_sem_fatura(meses: list[date]) -> list[date]:
    """Meses sem fatura entre a mais antiga e a mais recente importadas (buracos no histórico)."""
    if len(meses) < 2:
        return []
    existentes = {(m.year, m.month) for m in meses}
    primeiro, ultimo = min(meses), max(meses)
    faltam, ano, mes = [], primeiro.year, primeiro.month
    while (ano, mes) < (ultimo.year, ultimo.month):
        mes += 1
        if mes == 13:
            ano, mes = ano + 1, 1
        if (ano, mes) not in existentes and (ano, mes) < (ultimo.year, ultimo.month):
            faltam.append(date(ano, mes, 1))
    return faltam

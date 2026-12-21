"""Importação do extrato da conta: valida, deduplica e grava."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlmodel import Session, func, select

from core.escopo import CONTA
from core.importacao import hash_arquivo
from core.models import Extrato as ExtratoDB
from core.models import FuturoConta, LancamentoConta as LancamentoDB
from core.parser_conta import Extrato, parse_extrato
from core.regras import aplicar_regras
from core.transferencias import categorizar_transferencias, marcar_transferencias


@dataclass(frozen=True)
class ResultadoImportacaoConta:
    extrato_id: int | None
    periodo_inicio: date | None
    periodo_fim: date | None
    lidas: int
    inseridas: int
    ignoradas_duplicadas: int
    arquivo_ja_importado: bool = False
    classificadas_por_regra: int = 0
    futuros_gravados: int = 0  # agendamentos gravados (também ao reenviar um arquivo antigo)
    transferencias: int = 0  # pares entre contas diferentes identificados nesta importação
    banco: str | None = None


def hashes_dedup(extrato: Extrato) -> list[str]:
    """Um hash por lançamento, na ordem do arquivo.

    O extrato não traz identificador por linha, e extratos de períodos que se sobrepõem são
    esperados. A chave é (conta, data, descrição original, valor) + o índice da ocorrência: duas
    saídas idênticas no mesmo dia continuam distintas, e o mesmo lançamento recebe sempre o mesmo
    hash, seja qual for o arquivo em que apareça.
    """
    vistos: Counter[tuple] = Counter()
    saida = []
    for l in extrato.lancamentos:
        base = (extrato.conta, l.data.isoformat(), l.descricao_original, str(l.valor))
        if extrato.banco != "itau":  # o Itaú fica sem o banco para não mudar os hashes já gravados
            base = (extrato.banco, *base)
        vistos[base] += 1
        bruto = "|".join(map(str, (*base, vistos[base])))
        saida.append(hashlib.sha256(bruto.encode()).hexdigest())
    return saida


def importar_extrato(session: Session, conteudo: bytes, nome_arquivo: str) -> ResultadoImportacaoConta:
    """Importa o .xls. Idempotente: reimportar (ou sobrepor períodos) não duplica nada.

    Levanta ExtratoInvalido / SaldoNaoConfere (sem gravar nada) se o arquivo não for válido.
    """
    h_arq = hash_arquivo(conteudo)
    existente = session.exec(select(ExtratoDB).where(ExtratoDB.hash_arquivo == h_arq)).first()
    if existente:
        # Extratos importados antes de existir a seção de agendamentos não os têm gravados:
        # completa agora, sem mexer em mais nada.
        gravados = 0
        if not session.exec(select(FuturoConta.id).where(FuturoConta.extrato_id == existente.id)).first():
            gravados = _gravar_futuros(session, existente.id, parse_extrato(conteudo))
            session.commit()
        return ResultadoImportacaoConta(
            existente.id, existente.periodo_inicio, existente.periodo_fim, 0, 0, 0,
            arquivo_ja_importado=True, futuros_gravados=gravados,
        )

    extrato = parse_extrato(conteudo)
    hashes = hashes_dedup(extrato)
    ja_existem = set(session.exec(select(LancamentoDB.hash_dedup).where(LancamentoDB.hash_dedup.in_(hashes))))

    ext = ExtratoDB(
        arquivo=Path(nome_arquivo).name,
        hash_arquivo=h_arq,
        banco=extrato.banco,
        agencia=extrato.agencia,
        conta=extrato.conta,
        periodo_inicio=extrato.periodo_inicio,
        periodo_fim=extrato.periodo_fim,
        saldo_inicial=extrato.saldo_inicial,
        saldo_final=extrato.saldo_final,
    )
    session.add(ext)
    session.flush()

    novas = 0
    criados: list[LancamentoDB] = []
    for l, h in zip(extrato.lancamentos, hashes):
        if h in ja_existem:
            continue
        lanc = LancamentoDB(
            extrato_id=ext.id,
            data=l.data,
            descricao_original=l.descricao_original,
            descricao_normalizada=l.descricao_normalizada,
            valor=l.valor,
            tipo=l.tipo,
            conta=extrato.conta,
            hash_dedup=h,
        )
        session.add(lanc)
        criados.append(lanc)
        novas += 1
    futuros = _gravar_futuros(session, ext.id, extrato)
    # Antes das regras: transferência não é classificada.
    session.flush()
    transferencias = marcar_transferencias(session)
    categorizar_transferencias(session)
    # Regras valem para os lançamentos futuros: classifica o que acabou de entrar.
    aplicadas = aplicar_regras(
        session, [l for l in criados if l.tipo not in CONTA.tipos_fora], commit=False, escopo=CONTA
    )
    session.commit()
    return ResultadoImportacaoConta(
        ext.id, extrato.periodo_inicio, extrato.periodo_fim, len(extrato.lancamentos), novas,
        len(extrato.lancamentos) - novas, classificadas_por_regra=aplicadas.classificadas,
        futuros_gravados=futuros, transferencias=transferencias, banco=extrato.banco,
    )


def _gravar_futuros(session: Session, extrato_id: int, extrato: Extrato) -> int:
    for f in extrato.futuros:
        session.add(FuturoConta(extrato_id=extrato_id, data=f.data, descricao_original=f.descricao_original, valor=f.valor))
    return len(extrato.futuros)


@dataclass(frozen=True)
class ExtratoImportado:
    extrato_id: int
    periodo_inicio: date
    periodo_fim: date
    saldo_inicial: Decimal
    saldo_final: Decimal
    arquivo: str
    importado_em: datetime
    lancamentos: int  # lançamentos gravados a partir deste arquivo
    banco: str
    conta: str | None


def listar_extratos(session: Session) -> list[ExtratoImportado]:
    """Extratos já importados, do mais recente para o mais antigo."""
    q = (
        select(ExtratoDB, func.count(LancamentoDB.id))
        .join(LancamentoDB, LancamentoDB.extrato_id == ExtratoDB.id, isouter=True)
        .group_by(ExtratoDB.id)
        .order_by(ExtratoDB.periodo_fim.desc(), ExtratoDB.id.desc())
    )
    return [
        ExtratoImportado(e.id, e.periodo_inicio, e.periodo_fim, e.saldo_inicial, e.saldo_final,
                         e.arquivo, e.importado_em, n, e.banco, e.conta)
        for e, n in session.exec(q)
    ]

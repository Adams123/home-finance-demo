"""Parser do extrato da conta corrente Bradesco (.csv). Não depende de Streamlit nem de banco.

Formato (separado por `;`, UTF-8 com BOM ou Latin-1):
- 1ª linha: `Extrato de: Ag: NNNN | Conta: NNNNN-D`.
- Cabeçalho `Data;Histórico;Docto.;Crédito (R$);Débito (R$);Saldo (R$)`.
- Um lançamento por linha, com o **saldo após cada um**: é ele que valida a importação (e de onde
  sai o saldo anterior, que o arquivo não informa).
- A tabela acaba antes de `Os dados acima...` / `Lançamentos periódicos` / `Total`.

O arquivo não informa o nome da outra parte do Pix (só "PIX ENVIADO" / "PIX RECEBIDO").
"""

from __future__ import annotations

import csv
import io
import re
from decimal import Decimal

from core.parser_conta import (
    Extrato,
    ExtratoInvalido,
    LancamentoConta,
    SaldoNaoConfere,
    _para_data,
    _para_decimal,
    _rotulo,
    classificar_tipo,
    normalizar_descricao,
)

_RE_CONTA = re.compile(r"ag:\s*(\d+)\s*\|\s*conta:\s*([\d-]+)", re.IGNORECASE)
_FIM_DA_TABELA = ("os dados acima", "lancamentos periodicos", "total")


def _decodificar(dados: bytes) -> str:
    try:
        return dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        return dados.decode("latin-1")


def parse_bradesco(dados: bytes) -> Extrato:
    linhas = list(csv.reader(io.StringIO(_decodificar(dados)), delimiter=";"))
    agencia = conta = None
    cab = None
    for i, l in enumerate(linhas):
        if m := _RE_CONTA.search(";".join(l)):
            agencia, conta = m.groups()
        if len(l) >= 6 and _rotulo(l[0]) == "data" and _rotulo(l[1]).startswith("historico"):
            cab = i
            break
    if cab is None:
        raise ExtratoInvalido("CSV não reconhecido: cabeçalho do extrato Bradesco não encontrado.")
    if conta is None:
        raise ExtratoInvalido("Agência e conta não encontradas no topo do extrato.")

    saldo_inicial: Decimal | None = None
    saldo: Decimal | None = None
    lancamentos: list[LancamentoConta] = []
    for l in linhas[cab + 1 :]:
        l = list(l) + [""] * (6 - len(l))
        if any(_rotulo(c).startswith(_FIM_DA_TABELA) for c in l[:3]):
            break
        data = _para_data(l[0])
        if data is None:
            continue
        desc = re.sub(r"\s+", " ", l[1]).strip()
        credito, debito, informado = (_para_decimal(c.strip()) for c in l[3:6])
        if desc.upper().startswith("SALDO ANTERIOR"):
            saldo_inicial = saldo = informado
            continue
        if (credito is None and debito is None) or informado is None:
            raise ExtratoInvalido(f"Linha de {data:%d/%m/%Y} ({desc}) sem valor ou sem saldo.")
        valor = credito if credito is not None else -abs(debito)
        if saldo is None:  # primeira linha: o saldo anterior é o saldo dela menos o valor
            saldo_inicial = saldo = informado - valor
        saldo += valor
        if saldo != informado:
            raise SaldoNaoConfere(
                f"Saldo de {data:%d/%m/%Y}: o arquivo informa R$ {informado}, "
                f"mas os lançamentos resultam em R$ {saldo}."
            )
        norm = normalizar_descricao(desc.rstrip("*"))
        lancamentos.append(LancamentoConta(data, desc, norm, valor, classificar_tipo(norm, valor)))

    if not lancamentos:
        raise ExtratoInvalido("Nenhum lançamento encontrado no extrato.")
    datas = [l.data for l in lancamentos]
    if datas != sorted(datas):
        raise ExtratoInvalido("Lançamentos fora de ordem cronológica.")

    return Extrato(
        titular=None,
        agencia=agencia,
        conta=conta,
        atualizado_em=None,
        saldo_inicial=saldo_inicial,
        saldo_final=saldo,
        periodo_inicio=datas[0],
        periodo_fim=datas[-1],
        lancamentos=lancamentos,
        banco="bradesco",
    )

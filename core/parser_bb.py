"""Parser do extrato da conta corrente do Banco do Brasil (.csv). Sem Streamlit nem banco.

Formato (separado por vírgula, campos entre aspas, Latin-1):
- Cabeçalho `"Data","Lançamento","Detalhes","N° documento","Valor","Tipo Lançamento"`.
- `Saldo Anterior`, um `Saldo do dia` ao fim de cada dia e `S A L D O` no fim: os saldos (na coluna
  Valor) validam a importação.
- Valor já vem com sinal. A contraparte fica em `Detalhes`, depois de data/hora e CPF/CNPJ.

O arquivo não informa agência nem conta: considera-se que há uma única conta no BB.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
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

# Data/hora, CPF/CNPJ, "banco agência" da TED e a data de referência da tarifa: variam a cada linha
# e atrapalhariam regras e sugestões.
_RUIDO = re.compile(r"\b\d{2}/\d{2}(?:/\d{4})?(?: \d{2}:\d{2})?|\b\d{11,14}\b|\b\d{3} \d{4}\b")


def _decodificar(dados: bytes) -> str:
    if dados.startswith(b"\xef\xbb\xbf"):
        return dados.decode("utf-8-sig")
    return dados.decode("latin-1")


def parse_bb(dados: bytes) -> Extrato:
    linhas = list(csv.reader(io.StringIO(_decodificar(dados))))
    saldo_inicial: Decimal | None = None
    saldo: Decimal | None = None
    fim: date | None = None
    lancamentos: list[LancamentoConta] = []
    for l in linhas[1:]:
        if len(l) < 5 or (data := _para_data(l[0])) is None:
            continue
        rotulo = _rotulo(l[1])
        valor = _para_decimal(l[4])
        if valor is None:
            raise ExtratoInvalido(f"Linha de {data:%d/%m/%Y} ({l[1]}) sem valor.")
        if rotulo == "saldo anterior":
            saldo_inicial = saldo = valor
            continue
        if saldo is None:
            raise ExtratoInvalido("Saldo Anterior não encontrado: não dá para validar o extrato.")
        if rotulo in ("saldo do dia", "s a l d o"):
            if saldo != valor:
                raise SaldoNaoConfere(
                    f"Saldo de {data:%d/%m/%Y}: o arquivo informa R$ {valor}, "
                    f"mas os lançamentos resultam em R$ {saldo}."
                )
            fim = data
            if rotulo == "s a l d o":
                break
            continue
        desc = re.sub(r"\s+", " ", f"{l[1]} {l[2]}").strip()
        norm = normalizar_descricao(_RUIDO.sub("", desc))
        saldo += valor
        lancamentos.append(LancamentoConta(data, desc, norm, valor, classificar_tipo(norm, valor)))

    if not lancamentos:
        raise ExtratoInvalido("Nenhum lançamento encontrado no extrato.")
    datas = [l.data for l in lancamentos]
    if datas != sorted(datas):
        raise ExtratoInvalido("Lançamentos fora de ordem cronológica.")

    return Extrato(
        titular=None,
        agencia=None,
        conta=None,
        atualizado_em=None,
        saldo_inicial=saldo_inicial,
        saldo_final=saldo,
        periodo_inicio=datas[0],
        periodo_fim=max(fim or datas[-1], datas[-1]),  # o mês coberto vai além do último lançamento
        lancamentos=lancamentos,
        banco="bb",
    )

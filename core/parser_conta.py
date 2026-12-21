"""Parser do extrato da conta corrente. Não depende de Streamlit nem de banco.

`parse_extrato` reconhece o banco pelo conteúdo: Itaú (.xls, aqui) Bradesco (.csv,
`core/parser_bradesco.py`) ou Banco do Brasil (.csv, `core/parser_bb.py`).

Formato Itaú (aba única):
- Metadados no topo: `Nome:`, `Agência:`, `Conta:`, `Atualização:`.
- Uma linha de cabeçalho com `data | lançamento | ag./origem | valor (R$) | saldos (R$)`; a posição
  varia, então ela é localizada pelo texto.
- Linhas de lançamento: data `dd/mm/aaaa`, descrição e valor (+ entrada, - saída).
- `SALDO ANTERIOR` (saldo na coluna de saldos) e, ao fim de cada dia, `SALDO TOTAL DISPONÍVEL DIA`.
  Esses saldos permitem conferir a importação (equivalente ao "soma = total" da fatura).
  O texto "DISPONÍVEL" vem com a codificação corrompida no arquivo real; por isso casamos por prefixo.
- Depois, a seção `lançamentos futuros` (agendamentos): lida, mas não é movimentação realizada.

O .xls é o formato binário antigo; lemos com python-calamine, que também lê .xlsx (usado nos testes).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from python_calamine import CalamineWorkbook

CENTAVOS = Decimal("0.01")
_RE_DATA = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_RE_DATA_HORA = re.compile(r"(\d{2})/(\d{2})/(\d{4})(?:\s+\D+\s+(\d{2}):(\d{2}):(\d{2}))?")
_RE_SUFIXO_DATA = re.compile(r"\s*\d{2}/\d{2}$")  # "...MARCOS V03/07"
_RE_SUFIXO_DDMM = re.compile(r"(?<=[a-z])(\d{2})(\d{2})$")  # "...PAES E DE2510"
_RE_SUFIXO_ID = re.compile(r"\s+\d{3,}$")  # "DA CLARO S.A. 560367350"

TIPOS = ("entrada", "saida", "rendimento", "transferencia", "pagamento_fatura")


class ExtratoInvalido(ValueError):
    """O arquivo não segue o formato esperado do extrato Itaú."""


class SaldoNaoConfere(ExtratoInvalido):
    """O saldo do dia informado no arquivo difere do saldo recalculado pelos lançamentos."""


def _sem_acento(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in t if not unicodedata.combining(c))


def normalizar_descricao(texto: str) -> str:
    """minúsculas, sem acento, espaços colapsados, sem a data/identificador colados no fim.

    A descrição original é sempre preservada; a normalizada serve para regras e agrupamentos.
    """
    t = re.sub(r"\s+", " ", _sem_acento(texto).lower()).strip()
    t = _RE_SUFIXO_DATA.sub("", t)
    m = _RE_SUFIXO_DDMM.search(t)
    if m and 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12:
        t = t[: m.start()]
    t = _RE_SUFIXO_ID.sub("", t)
    t = t.rstrip(" -")
    return re.sub(r"^rscss-", "rscss ", t)  # "RSCSS-PD PAES" e "RSCSS PD PAES" são o mesmo estabelecimento


def classificar_tipo(descricao_normalizada: str, valor: Decimal) -> str:
    """Tipo estrutural do lançamento. Não é categoria: define só o que entra nas somas.

    - pagamento_fatura: débito do cartão de crédito (já detalhado no módulo do cartão);
    - transferencia: movimentação entre contas do próprio titular (TBI) ou de/para a poupança;
    - rendimento: rendimento de aplicação automática.
    """
    d = descricao_normalizada
    if d.startswith("fatura itau"):
        return "pagamento_fatura"
    if d.startswith(("tbi ", "aplicacao poupanca", "transferido da poupanca")):
        return "transferencia"
    if d.startswith(("rend pago", "rentab.invest")):
        return "rendimento"
    return "entrada" if valor > 0 else "saida"


@dataclass(frozen=True)
class LancamentoConta:
    data: date
    descricao_original: str
    descricao_normalizada: str
    valor: Decimal
    tipo: str


@dataclass(frozen=True)
class LancamentoFuturo:
    data: date
    descricao_original: str
    valor: Decimal


@dataclass(frozen=True)
class Extrato:
    titular: str | None
    agencia: str | None
    conta: str | None
    atualizado_em: datetime | None
    saldo_inicial: Decimal
    saldo_final: Decimal  # saldo anterior + todos os lançamentos
    periodo_inicio: date
    periodo_fim: date
    lancamentos: list[LancamentoConta] = field(default_factory=list)
    futuros: list[LancamentoFuturo] = field(default_factory=list)
    banco: str = "itau"

    @property
    def soma_entradas(self) -> Decimal:
        return sum((l.valor for l in self.lancamentos if l.valor > 0), Decimal("0"))

    @property
    def soma_saidas(self) -> Decimal:
        return sum((l.valor for l in self.lancamentos if l.valor < 0), Decimal("0"))


def _texto(v) -> str:
    if isinstance(v, float) and v.is_integer():  # agência 338 chega como 338.0
        v = int(v)
    return "" if v is None else str(v).strip()


def _rotulo(v) -> str:
    return _sem_acento(_texto(v)).lower()


def _para_decimal(v) -> Decimal | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v)).quantize(CENTAVOS)
    try:
        return Decimal(_texto(v).replace(".", "").replace(",", ".")).quantize(CENTAVOS)
    except Exception:
        return None


def _para_data(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    m = _RE_DATA.match(_texto(v))
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _ler_linhas(origem: str | Path | bytes | BinaryIO) -> list[list]:
    try:
        if isinstance(origem, (str, Path)):
            wb = CalamineWorkbook.from_path(str(origem))
        else:
            dados = origem if isinstance(origem, bytes) else origem.read()
            wb = CalamineWorkbook.from_filelike(BytesIO(dados))
        if not wb.sheet_names:
            raise ExtratoInvalido("O arquivo não tem nenhuma aba.")
        return wb.get_sheet_by_index(0).to_python()
    except ExtratoInvalido:
        raise
    except Exception as e:
        raise ExtratoInvalido(f"Não foi possível ler o arquivo como planilha do Excel ({e}).") from e


def _atualizacao(texto: str) -> datetime | None:
    m = _RE_DATA_HORA.search(texto)
    if not m:
        return None
    d, mes, a, h, mi, s = m.groups()
    return datetime(int(a), int(mes), int(d), int(h or 0), int(mi or 0), int(s or 0))


def parse_extrato(origem: str | Path | bytes | BinaryIO) -> Extrato:
    if isinstance(origem, (str, Path)):
        dados = Path(origem).read_bytes()
    else:
        dados = origem if isinstance(origem, bytes) else origem.read()
    # Planilhas são binárias (zip ou OLE); os extratos do Bradesco e do BB são texto.
    texto = dados.lstrip(b"\xef\xbb\xbf")
    if texto.startswith(b'"Data","Lan'):
        from core.parser_bb import parse_bb

        return parse_bb(dados)
    if texto.startswith(b"Extrato de:"):
        from core.parser_bradesco import parse_bradesco  # importa daqui os tipos comuns

        return parse_bradesco(dados)
    linhas = _ler_linhas(dados)
    meta: dict[str, str] = {}
    cab = None
    for i, l in enumerate(linhas):
        c0, c1 = _rotulo(l[0] if l else None), _rotulo(l[1] if len(l) > 1 else None)
        if c0 == "data" and c1.startswith("lancamento"):
            cab = i
            break
        if c0.endswith(":"):
            meta[c0.rstrip(":")] = _texto(l[1] if len(l) > 1 else None)
    if cab is None:
        raise ExtratoInvalido("Cabeçalho da tabela (data | lançamento | valor | saldos) não encontrado.")

    saldo_inicial: Decimal | None = None
    saldos_dia: dict[date, Decimal] = {}
    lancamentos: list[LancamentoConta] = []
    futuros: list[LancamentoFuturo] = []
    futuro = False
    for l in linhas[cab + 1 :]:
        l = list(l) + [None] * (5 - len(l))
        c0 = _rotulo(l[0])
        if c0.startswith("lancamentos futuros") or c0.startswith("saidas futuras"):
            futuro = True
            continue
        data = _para_data(l[0])
        if data is None:  # rótulos de seção, linhas vazias
            continue
        desc = re.sub(r"\s+", " ", _texto(l[1]))
        valor, saldo = _para_decimal(l[3]), _para_decimal(l[4])
        rotulo = _rotulo(l[1])
        if rotulo.startswith("saldo anterior"):
            if saldo is None:
                raise ExtratoInvalido("SALDO ANTERIOR sem valor.")
            saldo_inicial = saldo
        elif rotulo.startswith("saldo total") or rotulo.startswith("saldo do dia"):
            if saldo is not None:
                saldos_dia[data] = saldo
        elif valor is not None and desc:
            if futuro:
                futuros.append(LancamentoFuturo(data, desc, valor))
            else:
                norm = normalizar_descricao(desc)
                lancamentos.append(LancamentoConta(data, desc, norm, valor, classificar_tipo(norm, valor)))

    if saldo_inicial is None:
        raise ExtratoInvalido("SALDO ANTERIOR não encontrado: não dá para validar o extrato.")
    if not lancamentos:
        raise ExtratoInvalido("Nenhum lançamento encontrado no extrato.")
    datas = [l.data for l in lancamentos]
    if datas != sorted(datas):
        raise ExtratoInvalido("Lançamentos fora de ordem cronológica.")

    # Validação: o saldo recalculado ao fim de cada dia deve bater com o saldo informado.
    acumulado = saldo_inicial
    por_dia: dict[date, Decimal] = {}
    for l in lancamentos:
        por_dia[l.data] = por_dia.get(l.data, Decimal("0")) + l.valor
    for dia in sorted(por_dia):
        acumulado += por_dia[dia]
        if dia in saldos_dia and saldos_dia[dia] != acumulado:
            raise SaldoNaoConfere(
                f"Saldo de {dia:%d/%m/%Y}: o arquivo informa R$ {saldos_dia[dia]}, "
                f"mas os lançamentos resultam em R$ {acumulado}."
            )

    return Extrato(
        titular=meta.get("nome") or None,
        agencia=meta.get("agencia") or None,
        conta=meta.get("conta") or None,
        atualizado_em=_atualizacao(meta.get("atualizacao", "")),
        saldo_inicial=saldo_inicial,
        saldo_final=acumulado,
        periodo_inicio=min(datas),
        periodo_fim=max(datas),
        lancamentos=lancamentos,
        futuros=futuros,
    )

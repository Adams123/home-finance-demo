"""Parser da fatura Itaú (xlsx). Não depende de Streamlit nem de banco."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from openpyxl import load_workbook

CENTAVOS = Decimal("0.01")
_RE_PARCELA = re.compile(r"parcela\s+(\d+)\s+de\s+(\d+)", re.IGNORECASE)
_RE_ABA = re.compile(r"(\d{2})\D+(\d{2,4})")
_RE_TITULO = re.compile(r"([a-z]+)\s*/\s*(\d{4})")
_RE_FINAL = re.compile(r"final\s+(\d{4})", re.IGNORECASE)
_MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
# Cidades coladas no fim da descrição. Melhor esforço: a descrição original é sempre preservada.
_CIDADES = ("sao paulo", "brasilia", "brasli", "osasco", "guarulhos", "curitiba", "valentim gent")


class FaturaInvalida(ValueError):
    """O arquivo não segue o formato esperado da fatura Itaú."""


def _sem_acento(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in t if not unicodedata.combining(c))


def normalizar_descricao(texto: str) -> str:
    """minúsculas, sem acento, espaços colapsados, sem cidade/país colados no fim."""
    t = re.sub(r"\s+", " ", _sem_acento(texto).lower()).strip()
    if t.endswith("br") and len(t) > 4:
        t = t[:-2].rstrip()
    for cidade in _CIDADES:
        if t.endswith(cidade) and len(t) > len(cidade):
            t = t[: -len(cidade)].rstrip()
            break
    return t


@dataclass(frozen=True)
class Lancamento:
    data_compra: date
    descricao_original: str
    valor: Decimal
    parcela_atual: int | None
    parcela_total: int | None
    titularidade: str | None
    nome: str | None
    tipo_cartao: str | None
    final_cartao: str | None

    @property
    def tipo(self) -> str:
        """compra | pagamento | estorno (negativos que não são pagamento da fatura)."""
        if self.valor >= 0:
            return "compra"
        return "pagamento" if "pagamento" in self.descricao_original.lower() else "estorno"

    @property
    def descricao_normalizada(self) -> str:
        return normalizar_descricao(self.descricao_original)


@dataclass(frozen=True)
class Fatura:
    mes_referencia: date  # sempre dia 1 do mês da fatura
    vencimento: date | None
    valor_total: Decimal
    final_cartao: str | None
    lancamentos: list[Lancamento] = field(default_factory=list)

    @property
    def soma_positivos(self) -> Decimal:
        return sum((l.valor for l in self.lancamentos if l.valor > 0), Decimal("0"))

    @property
    def soma_estornos(self) -> Decimal:
        """Créditos da fatura que não são o pagamento da fatura anterior (valores negativos)."""
        return sum((l.valor for l in self.lancamentos if l.tipo == "estorno"), Decimal("0"))

    @property
    def total_confere(self) -> bool:
        """O valor da fatura bate com os lançamentos, de um destes dois jeitos do Itaú:

        - total = soma das compras: o crédito (estorno) foi descontado no pagamento da fatura
          anterior e aparece aqui só como registro (visto em set/out de 2026);
        - total = compras + estornos: o crédito abateu o total desta fatura, como num
          'Cancelamento Parcial De Compra' (visto em jul/2026).
        """
        return self.valor_total in (self.soma_positivos, self.soma_positivos + self.soma_estornos)


def _para_decimal(v) -> Decimal:
    if isinstance(v, Decimal):
        return v.quantize(CENTAVOS)
    if isinstance(v, (int, float)):
        return Decimal(str(v)).quantize(CENTAVOS)
    s = str(v).replace("R$", "").strip()
    if "," in s:  # formato brasileiro 1.234,56
        s = s.replace(".", "").replace(",", ".")
    return Decimal(s).quantize(CENTAVOS)


def _para_data(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return datetime.strptime(v.strip(), "%d/%m/%Y").date()
        except ValueError:
            return None
    return None


def _texto(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _rotulo(v) -> str:
    return _sem_acento(str(v)).lower().strip() if v is not None else ""


def _mes_referencia(titulo_aba: str, textos_acima: list[str]) -> date:
    m = _RE_ABA.search(titulo_aba)
    if m and 1 <= int(m.group(1)) <= 12:
        ano = int(m.group(2))
        return date(ano + 2000 if ano < 100 else ano, int(m.group(1)), 1)
    for texto in textos_acima:  # ex.: "Fatura Fechada - Novembro/2026"
        t = _RE_TITULO.search(_rotulo(texto))
        if t and t.group(1) in _MESES:
            return date(int(t.group(2)), _MESES[t.group(1)], 1)
    raise FaturaInvalida("Não foi possível determinar o mês de referência da fatura.")


def parse_fatura(origem: str | Path | bytes | BinaryIO) -> Fatura:
    """Lê o xlsx da fatura. O cabeçalho é localizado pela linha que contém 'Data'."""
    if isinstance(origem, bytes):
        origem = BytesIO(origem)
    try:
        wb = load_workbook(origem, data_only=True)
    except Exception as e:  # arquivo corrompido / não é xlsx
        raise FaturaInvalida(f"Arquivo não é um xlsx válido: {e}") from e
    ws = wb.worksheets[0]

    linhas: dict[int, dict[int, object]] = {}
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None and str(c.value).strip():
                linhas.setdefault(c.row, {})[c.column] = c.value

    linha_cab = next(
        (
            r
            for r in sorted(linhas)
            if {"data", "lancamento"} <= {_rotulo(v) for v in linhas[r].values()}
        ),
        None,
    )
    if linha_cab is None:
        raise FaturaInvalida("Cabeçalho da tabela (coluna 'Data') não encontrado.")
    cols = {_rotulo(v): c for c, v in linhas[linha_cab].items()}
    if "valor" not in cols:
        raise FaturaInvalida("Coluna obrigatória ausente: 'Valor'.")

    # Metadados: linha com rótulos 'Valor' e 'Vencimento'; os valores ficam na linha seguinte.
    valor_total: Decimal | None = None
    vencimento: date | None = None
    final_cartao: str | None = None
    for r in sorted(r for r in linhas if r < linha_cab):
        rotulos = {_rotulo(v): c for c, v in linhas[r].items()}
        if "valor" in rotulos and "vencimento" in rotulos:
            prox = linhas.get(r + 1, {})
            if rotulos["valor"] in prox:
                valor_total = _para_decimal(prox[rotulos["valor"]])
            vencimento = _para_data(prox.get(rotulos["vencimento"]))
            for v in prox.values():
                if isinstance(v, str) and (m := _RE_FINAL.search(v)):
                    final_cartao = m.group(1)
    if valor_total is None:
        raise FaturaInvalida("Valor total da fatura não encontrado nos metadados.")

    textos_acima = [str(v) for r, cs in linhas.items() if r < linha_cab for v in cs.values()]
    mes_ref = _mes_referencia(ws.title, textos_acima)

    lancamentos: list[Lancamento] = []
    for r in range(linha_cab + 1, ws.max_row + 1):
        linha = linhas.get(r, {})
        if cols["data"] not in linha:
            break  # primeira linha sem data (vazia / Subtotal) encerra a tabela
        data = _para_data(linha[cols["data"]])
        if data is None:
            raise FaturaInvalida(f"Data inválida na linha {r}: {linha[cols['data']]!r}.")

        def get(nome: str, linha=linha):
            c = cols.get(nome)
            return linha.get(c) if c else None

        parc = _RE_PARCELA.search(str(get("parcelamento") or ""))
        cartao = _texto(get("numero do cartao"))
        lancamentos.append(
            Lancamento(
                data_compra=data,
                descricao_original=_texto(get("lancamento")) or "",
                valor=_para_decimal(get("valor")),
                parcela_atual=int(parc.group(1)) if parc else None,
                parcela_total=int(parc.group(2)) if parc else None,
                titularidade=_texto(get("titularidade")),
                nome=_texto(get("nome")),
                tipo_cartao=_texto(get("tipo do cartao")),
                final_cartao=cartao.replace("*", "") if cartao else None,
            )
        )

    if not lancamentos:
        raise FaturaInvalida("Nenhum lançamento encontrado.")
    return Fatura(mes_ref, vencimento, valor_total, final_cartao, lancamentos)

"""Planejamento da compra da casa: quanto de imóvel cabe e quando. Sem banco e sem Streamlit.

- Financiamento: SAC (a 1ª parcela é a maior) ou Price (parcela fixa), a juros efetivos ao ano.
  A TR não é considerada. `seguros_mes` (seguros e tarifa) entra na parcela.
- Entrada: preço − financiado. O FGTS abate a entrada, nunca a documentação.
- Documentação (ITBI, cartório, avaliação) é paga à vista. Padrões do Distrito Federal, todos
  substituíveis: ITBI da Lei 7.635/2024 e tabela de emolumentos 2026 (ISS incluído). Com
  financiamento, o contrato do banco vale como escritura: paga-se o registro da compra e o da
  alienação fiduciária. Sem financiamento, escritura e um registro.
- Dinheiro disponível em cada mês: saldo previsto da conta menos a folga + poupança (e reserva, se
  escolhida), tudo rendendo conforme a Selic.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import asdict, dataclass, fields, replace
from datetime import date

import pandas as pd

from core.previsao import DadosPrevisao, Parametros, projetar

URL_SELIC = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados/ultimos/1?formato=json"  # meta, % a.a.
SISTEMAS = ("SAC", "Price")
COTA_MAXIMA = {"SAC": 80.0, "Price": 70.0}
ITBI_DF = {"usado": 2.0, "novo": 1.0}  # novo = primeira transmissão do imóvel
# (até este valor de imóvel, emolumento em R$); a última faixa vale daí para cima
REGISTRO_DF = (
    (32844.44, 701.11), (82111.11, 885.62), (164222.21, 1070.12), (262755.54, 1199.28), (574777.74, 1383.78),
    (870377.72, 1568.29), (1149555.47, 1752.80), (1477999.89, 1937.29), (1970666.52, 2121.80),
    (float("inf"), 2306.30),
)
ESCRITURA_DF = (
    (9524.89, 461.27), (15272.67, 701.11), (28738.89, 1439.13), (57477.78, 1937.29), (85888.21, 2029.55),
    (200351.09, 2121.80), (343224.42, 2306.30), (858882.16, 2490.81), (1313777.69, 2675.32),
    (1806444.32, 2859.81), (float("inf"), 3044.32),
)
RENDIMENTOS = ("poupanca", "cdi")


@dataclass(frozen=True)
class ParametrosCasa:
    valor_imovel: float = 0.0  # 0 = sem imóvel definido
    fgts: float = 0.0  # titular
    fgts_deposito_mensal: float = 0.0
    fgts_conjuge: float = 0.0
    fgts_conjuge_deposito_mensal: float = 0.0
    parcela_maxima: float = 0.0
    anos: int = 30
    juros_aa: float = 11.19  # Caixa SBPE de balcão, sem a TR
    sistema: str = "SAC"
    seguros_mes: float = 150.0
    financiamento_max_pct: float = 80.0
    imovel_novo: bool = False
    primeiro_imovel: bool = False  # 1ª compra residencial pelo SFH: metade no registro (Lei 6.015, art. 290)
    itbi_pct: float | None = None  # None = alíquota do DF
    cartorio: float | None = None  # None = tabela do DF; um valor substitui escritura e registro
    taxas_fixas: float = 3500.0
    selic_aa: float = 0.0  # 0 = usar a do Banco Central
    rendimento: str = "poupanca"
    pct_cdi: float = 100.0
    usar_reserva: bool = False
    aplicar_sobra: bool = True
    folga: float = 0.0

    @classmethod
    def de_dict(cls, d: dict | None) -> ParametrosCasa:
        nomes = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in nomes})

    def como_dict(self) -> dict:
        return asdict(self)


def selic_atual(timeout: float = 8) -> float | None:
    """Meta Selic publicada pelo Banco Central (None se a consulta falhar)."""
    try:
        with urllib.request.urlopen(URL_SELIC, timeout=timeout) as r:
            return float(json.load(r)[0]["valor"])
    except (OSError, ValueError, LookupError):
        return None


def taxa_mensal(aa: float) -> float:
    return (1 + aa / 100) ** (1 / 12) - 1


def rendimento_mensal(p: ParametrosCasa, selic_aa: float) -> float:
    """Fração ao mês. Poupança: 0,5% com Selic acima de 8,5%, senão 70% da Selic. CDI ≈ Selic − 0,10."""
    if selic_aa <= 0:
        return 0.0
    if p.rendimento == "poupanca":
        return 0.005 if selic_aa > 8.5 else taxa_mensal(0.7 * selic_aa)
    return taxa_mensal(max(selic_aa - 0.10, 0) * p.pct_cdi / 100)


def financiavel(p: ParametrosCasa) -> float:
    """Maior valor financiável cuja 1ª parcela (com seguros) cabe na parcela máxima."""
    livre, n, i = p.parcela_maxima - p.seguros_mes, p.anos * 12, taxa_mensal(p.juros_aa)
    if livre <= 0 or n <= 0:
        return 0.0
    if i == 0:
        return livre * n
    return livre / (1 / n + i) if p.sistema == "SAC" else livre * (1 - (1 + i) ** -n) / i


@dataclass(frozen=True)
class Financiamento:
    valor: float
    primeira: float
    ultima: float
    total_pago: float  # com seguros
    juros: float


def parcelas(valor: float, p: ParametrosCasa) -> Financiamento:
    n, i = p.anos * 12, taxa_mensal(p.juros_aa)
    if valor <= 0 or n <= 0:
        return Financiamento(0.0, 0.0, 0.0, 0.0, 0.0)
    if p.sistema == "SAC":
        amort = valor / n
        primeira, ultima, juros = amort + valor * i, amort * (1 + i), valor * i * (n + 1) / 2
    else:
        primeira = ultima = valor / n if i == 0 else valor * i / (1 - (1 + i) ** -n)
        juros = primeira * n - valor
    s = p.seguros_mes
    return Financiamento(
        round(valor, 2), round(primeira + s, 2), round(ultima + s, 2),
        round(valor + juros + s * n, 2), round(juros, 2),
    )


def aliquota_itbi(p: ParametrosCasa) -> float:
    return p.itbi_pct if p.itbi_pct is not None else ITBI_DF["novo" if p.imovel_novo else "usado"]


def _faixa(tabela, valor: float) -> float:
    return next(v for ate, v in tabela if valor <= ate)


def custas_cartorio(preco: float, financiado: float, p: ParametrosCasa) -> float:
    if preco <= 0:
        return 0.0
    if p.cartorio is not None:
        return p.cartorio
    registro = _faixa(REGISTRO_DF, preco)
    if financiado <= 0:
        return round(registro + _faixa(ESCRITURA_DF, preco), 2)
    return round(2 * registro * (0.5 if p.primeiro_imovel else 1.0), 2)


def documentacao(preco: float, financiado: float, p: ParametrosCasa) -> float:
    if preco <= 0:
        return 0.0
    return round(preco * aliquota_itbi(p) / 100 + custas_cartorio(preco, financiado, p) + p.taxas_fixas, 2)


@dataclass(frozen=True)
class Compra:
    preco: float
    financiado: float
    fgts_usado: float
    entrada_dinheiro: float
    itbi: float
    cartorio: float
    documentacao: float  # itbi + cartório + outras taxas

    @property
    def dinheiro(self) -> float:
        """Tudo que sai do bolso na compra (fora o FGTS)."""
        return round(self.entrada_dinheiro + self.documentacao, 2)


def montar_compra(preco: float, fgts: float, p: ParametrosCasa) -> Compra:
    fin = round(min(financiavel(p), preco * p.financiamento_max_pct / 100), 2)
    usado = round(max(min(fgts, preco - fin), 0.0), 2)
    return Compra(
        preco, fin, usado, round(preco - fin - usado, 2), round(preco * aliquota_itbi(p) / 100, 2),
        custas_cartorio(preco, fin, p), documentacao(preco, fin, p),
    )


def preco_maximo(dinheiro: float, fgts: float, p: ParametrosCasa) -> float:
    """Imóvel mais caro que dá para comprar com esse dinheiro e FGTS, respeitando a parcela máxima.

    Busca binária: o que sai do bolso nunca diminui quando o preço sobe (o cartório é em faixas)."""
    cabe = lambda preco: montar_compra(preco, fgts, p).dinheiro <= dinheiro
    if not cabe(1):
        return 0.0
    menor, maior = 1, int(financiavel(p) + fgts + max(dinheiro, 0)) + 1
    while maior - menor > 1:
        meio = (menor + maior) // 2
        menor, maior = (meio, maior) if cabe(meio) else (menor, meio)
    return float(menor)


def disponibilidade(dados: DadosPrevisao, par: Parametros, p: ParametrosCasa, selic_aa: float, meses: int) -> pd.DataFrame:
    """Mês a mês: `conta` (sobra acima da folga), `guardado`, `dinheiro` (soma), `fgts`, `resultado`,
    `receitas` e `saldo`. Os cenários considerados são os que vierem em `dados`."""
    i = rendimento_mensal(p, selic_aa)
    prev = projetar(dados, replace(par, horizonte=meses, rendimento_poupanca=i * 100, rendimento_reserva=i * 100))
    linhas, rendido, anterior = [], 0.0, dados.saldo_inicial
    for k, (r, g) in enumerate(zip(prev.resumo.to_dict("records"), prev.poupanca.to_dict("records"))):
        if p.aplicar_sobra:
            rendido = rendido * (1 + i) + max(anterior - p.folga, 0.0) * i
        anterior = r["saldo"]
        conta = r["saldo"] - p.folga + rendido
        guardado = g["poupanca"] + (g["reserva"] if p.usar_reserva else 0.0)
        linhas.append({
            "mes": r["mes"], "conta": round(conta, 2), "guardado": round(guardado, 2),
            "dinheiro": round(conta + guardado, 2), "fgts": round(
                p.fgts + p.fgts_conjuge + (p.fgts_deposito_mensal + p.fgts_conjuge_deposito_mensal) * k, 2),
            "receitas": r["receitas"], "resultado": r["resultado"], "saldo": r["saldo"],
        })
    return pd.DataFrame(linhas)


def primeiro_mes_possivel(disp: pd.DataFrame, p: ParametrosCasa) -> date | None:
    """Primeiro mês em que entrada e documentação do imóvel definido cabem no dinheiro disponível."""
    for r in disp.to_dict("records"):
        if montar_compra(p.valor_imovel, r["fgts"], p).dinheiro <= r["dinheiro"]:
            return r["mes"]
    return None

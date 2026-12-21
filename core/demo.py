"""Dados fictícios para a demonstração do app. Sem Streamlit.

Gera faturas do cartão (xlsx no layout do Itaú) e extratos dos três bancos (Itaú em xlsx, Bradesco e
BB em csv) e passa tudo pelos importadores de verdade, então o demo exercita o mesmo caminho do uso
real: validação, deduplicação, regras, transferências entre contas e conciliação. Depois grava a
configuração do Planejamento.

Tudo é determinístico (mesma semente) e calculado a partir da data de hoje: o demo nunca fica velho.
Pessoas, valores e lojas são inventados.
"""

from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from sqlmodel import Session, select

from core import planejamento as pl
from core.casa import ParametrosCasa
from core.categorias import classificar_manual, criar_categoria
from core.escopo import CARTAO, CONTA
from core.importacao import importar_fatura
from core.importacao_conta import importar_extrato
from core.models import LancamentoConta, Transacao
from core.regras import aplicar_regras, criar_regra

NOMES = "Marcos Andrade,Beatriz Lima"  # titular e cônjuge do demo (ver core.titulares)
SEMENTE = 20260
MESES_PT = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro",
            "Novembro", "Dezembro"]
HISTORICO_MESES = 12


def mes_mais(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def _dia(mes: date, dia: int) -> date:
    return mes.replace(day=min(dia, 28))


# ---- cartão ----------------------------------------------------------------------------------------------

CARTOES = [
    ("Marcos Andrade", "Titular", "Físico", "****1111"),
    ("Marcos Andrade", "Titular", "Virtual recorrente", "****2222"),
    ("Beatriz Lima", "Adicional", "Físico", "****3333"),
]

# (categoria, subcategoria de, regra, descrição na fatura, valor mín, máx, vezes mín, máx no mês, cartão)
COMPRAS = [
    ("Alimentação", None, None, None, 0, 0, 0, 0, 0),
    ("Mercado", "Alimentação", "bom preco", "Mercado Bom Precobrasiliabr", 150, 380, 4, 6, 0),
    ("Mercado", "Alimentação", "hortifruti", "Hortifruti Vilabrasiliabr", 45, 140, 2, 3, 2),
    ("Restaurantes", "Alimentação", "ifd*", "Ifd*sabor Caseirobrasiliabr", 38, 95, 3, 5, 0),
    ("Restaurantes", "Alimentação", "ifd*", "Ifd*pizzaria Napolibrasiliabr", 60, 130, 1, 3, 2),
    ("Restaurantes", "Alimentação", "restaurante", "Restaurante Sabor Mineirobrasiliabr", 90, 240, 1, 3, 0),
    ("Transporte", None, None, None, 0, 0, 0, 0, 0),
    ("Aplicativos", "Transporte", "uber", "Dl*uberridessao Paulobr", 14, 48, 6, 10, 1),
    ("Combustível", "Transporte", "posto estrela", "Posto Estrelabrasiliabr", 170, 270, 2, 3, 0),
    ("Saúde", None, None, None, 0, 0, 0, 0, 0),
    ("Farmácia", "Saúde", "drogaria", "Drogaria Vida Boabrasiliabr", 28, 190, 2, 4, 2),
    ("Consultas", "Saúde", "clinica", "Clinica Bem Estarbrasiliabr", 280, 420, 0, 1, 0),
    ("Lazer", None, None, None, 0, 0, 0, 0, 0),
    ("Cinema e eventos", "Lazer", "cinemax", "Cinemax Shoppingbrasiliabr", 44, 160, 1, 2, 2),
    ("Assinaturas", "Lazer", "netflix", "Netflix.comsao Paulobr", 55.90, 55.90, 1, 1, 1),
    ("Assinaturas", "Lazer", "spotify", "Spotify Abbrasiliabr", 21.90, 21.90, 1, 1, 1),
    ("Assinaturas", "Lazer", "youtube", "Dl*googleyoutubesao Paulobr", 24.90, 24.90, 1, 1, 1),
    ("Educação", None, "idiomas", "Curso Idiomas Fluentbrasiliabr", 389, 389, 1, 1, 1),
    ("Compras online", None, "mercadolivre", "Mercadolivre*lojaguiasao Paulobr", 60, 420, 1, 3, 1),
    ("Compras online", None, "shopee", "Shopee *Lojaxsao Paulobr", 25, 190, 1, 3, 1),
    ("Compras online", None, "amazon", "Amazon Marketplacesao Paulobr", 40, 310, 0, 2, 1),
    ("Casa", None, "leroy", "Leroy Casabrasiliabr", 90, 650, 0, 1, 0),
    ("Pets", None, "petz", "Petz Brasiliabr", 70, 230, 1, 2, 2),
]
# sem regra: ficam "Sem categoria" para mostrar Classificar e Sugestões
SEM_REGRA = [
    ("Feira Livre Boxe 12brasiliabr", 35, 95, 0), ("Chaveiro Rapidobrasiliabr", 30, 120, 0),
    ("Papelaria Cia do Lapisbrasiliabr", 22, 110, 2), ("Lavanderia Espumabrasiliabr", 55, 140, 2),
    ("Floricultura Jardimbrasiliabr", 60, 180, 2),
]
# (descrição, valor da parcela, parcelas, mês da 1ª parcela em relação ao mês atual, dia da compra, cartão)
PARCELADOS = [
    ("Latam Airlinessao Paulobr", 487.50, 6, -4, 9, 0),
    ("Smart Tv Magaluonlinesao Paulobr", 329.90, 10, -7, 14, 0),
    ("Notebook Dellsao Paulobr", 415.00, 12, -10, 20, 0),
    ("Geladeira Electroluxbrasiliabr", 289.00, 12, -3, 5, 0),
    ("Fogao Brastempsao Paulobr", 215.00, 8, 0, 16, 0),
    ("Booking Hotelsamsterdambr", 640.00, 4, -1, 22, 0),
    ("Sofa Tok Stokbrasiliabr", 120.00, 18, -14, 11, 2),
]
REGRAS_PARCELADOS = [("latam", "Viagem"), ("booking", "Viagem"), ("smart tv", "Casa"), ("geladeira", "Casa"), ("fogao", "Casa"),
                     ("sofa", "Casa"), ("notebook", "Compras online")]


@dataclass
class Linha:
    data: date
    descricao: str
    parcela: str | None
    valor: float
    cartao: int


def _fatura(mes: date, rng: random.Random, hoje_mes: date, pago_anterior: float | None, credito: tuple[str, float] | None,
            ) -> list[Linha]:
    """Lançamentos da fatura do mês (vence dia 6; as compras são do mês anterior)."""
    antes = mes_mais(mes, -1)
    linhas: list[Linha] = []
    for cat, pai, regra, desc, vmin, vmax, nmin, nmax, c in COMPRAS:
        if not desc:
            continue
        for _ in range(rng.randint(nmin, nmax)):
            linhas.append(Linha(_dia(antes, rng.randint(1, 28)), desc, None, round(rng.uniform(vmin, vmax), 2), c))
    for desc, vmin, vmax, c in rng.sample(SEM_REGRA, k=rng.randint(1, 3)):
        linhas.append(Linha(_dia(antes, rng.randint(1, 28)), desc, None, round(rng.uniform(vmin, vmax), 2), c))
    for desc, valor, n, inicio, dia, c in PARCELADOS:
        k = (mes.year * 12 + mes.month) - (mes_mais(hoje_mes, inicio).year * 12 + mes_mais(hoje_mes, inicio).month) + 1
        if 1 <= k <= n:
            compra = _dia(mes_mais(hoje_mes, inicio - 1), dia)
            linhas.append(Linha(compra, desc, f"Parcela {k} de {n}", valor, c))
    if credito:
        linhas.append(Linha(_dia(antes, 20), credito[0], None, -credito[1], 0))
    if pago_anterior is not None:
        linhas.insert(0, Linha(_dia(antes, 6), "Pagamento Debito Automatico", None, -pago_anterior, 0))
    return sorted(linhas, key=lambda l: l.data)


def _xlsx_fatura(mes: date, linhas: list[Linha], total: float) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = f"Fatura {mes.month:02d}-{mes.year % 100:02d}"
    ws["B3"], ws["C3"] = "Nome", "Marcos Andrade"
    ws["B8"] = f"Fatura Fechada - {MESES_PT[mes.month - 1]}/{mes.year}"
    ws["B9"], ws["G9"], ws["I9"] = "Cartão", "Valor", "Vencimento"
    ws["B10"] = "Banco Exemplo Visa - final 1111"
    ws["G10"], ws["I10"] = total, datetime(mes.year, mes.month, 6)
    h = 14
    ws.cell(h - 1, 2, "Lançamentos")
    cab = ["Data", "Lançamento", "Parcelamento", "Valor", None, "Titularidade", "Nome", "Tipo do cartão", "Número do cartão"]
    for i, t in enumerate(cab):
        ws.cell(h, 2 + i, t)
    for r, l in enumerate(linhas, start=h + 1):
        nome, tit, tipo, final = CARTOES[l.cartao]
        for i, v in enumerate([datetime(l.data.year, l.data.month, l.data.day), l.descricao, l.parcela, l.valor, None,
                               tit, nome, tipo, final]):
            ws.cell(r, 2 + i, v)
    fim = h + len(linhas) + 2
    ws.cell(fim, 4, "Subtotal  ")
    ws.cell(fim + 4, 2, "Importante saber")
    ws.cell(fim + 5, 2, "Texto de rodapé fictício.")
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---- conta corrente ---------------------------------------------------------------------------------------

SALARIO_MARCOS = (5400.0, 6200.0)  # adiantamento (dia 15) e final (dia 28)
REAJUSTE_MARCOS = 1.05  # a partir de REAJUSTE_EM meses atrás
REAJUSTE_EM = 3
SALARIO_BEATRIZ = 8900.0
DEPOSITO_ITAU = 4500.0  # Beatriz → Itaú (transferência)
DEPOSITO_BB = 3000.0  # Beatriz → BB (transferência)


def _fmt(v: float) -> str:
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _movimentos(mes: date, hoje: date, rng: random.Random, hoje_mes: date, pago: dict[date, float],
                ) -> dict[str, list[tuple[date, str, float]]]:
    """Lançamentos do mês em cada banco: (data, descrição, valor)."""
    m = f"{mes.month:02d}"
    reajuste = REAJUSTE_MARCOS if mes >= mes_mais(hoje_mes, -REAJUSTE_EM) else 1.0
    adiant, final = (round(v * reajuste, 2) for v in SALARIO_MARCOS)
    d = lambda dia: _dia(mes, dia)
    itau: list[tuple[date, str, float]] = [
        (d(15), f"PIX TRANSF MARCOS V15/{m}", adiant),
        (d(28), f"PIX TRANSF MARCOS V28/{m}", final),
        (d(27), f"PIX TRANSF BEATRIZ V27/{m}", DEPOSITO_ITAU),
        (d(10), "PAG BOLETO IMOBILIARIA SOL", -4150.00),
        (d(12), "PAG BOLETO CONDOMINIO VERDE", -980.00),
        (d(14), "PAG BOLETO ENEL DISTRIBUICAO", -round(rng.uniform(180, 260), 2)),
        (d(8), "DA CLARO S.A. 560367350", -129.90),
        (d(5), "PAG BOLETO UNIMED SAUDE", -1280.00),
        (d(20), "PREMIO VGBL 0123", -450.00),
        (d(3), "PACOTE DE SERVICOS", -49.00),
        (d(9), f"PIX TRANSF JOANA D {d(9):%d}/{m}", -280.00),
        (d(22), "REND PAGO APLIC AUT MAIS", round(rng.uniform(0.3, 3.0), 2)),
    ]
    if mes in pago:
        itau.append((_dia(mes, 6), "FATURA ITAU UNICLASS VS IN", -pago[mes]))
    if mes.month == 11:  # 13º salário em duas parcelas: fim de novembro e dia 18 de dezembro
        itau.append((date(mes.year, 11, 29), f"PIX TRANSF MARCOS V29/{m}", round(5800 * reajuste, 2)))
    if mes.month == 12:
        itau.append((d(18), f"PIX TRANSF MARCOS V18/{m}", round(5800 * reajuste, 2)))
    if mes.month % 2 == 0:
        itau.append((d(17), "CREDITO REEMBOLSO UNIMED", round(rng.uniform(210, 480), 2)))
    if mes.month == 1:
        itau.append((d(16), "PAG BOLETO IPTU DF 2026", -2840.00))
    if mes.month == 6:
        itau.append((d(19), "PAG BOLETO SEGURO AUTO", -3620.00))
    for _ in range(rng.randint(5, 8)):
        dia = rng.randint(1, 28)
        itau.append((d(dia), f"RSCSS PD PAES E DE{dia:02d}{m}", -round(rng.uniform(14, 48), 2)))
    for _ in range(rng.randint(1, 3)):
        itau.append((d(rng.randint(1, 28)), "ESTAC SHOPPING BRASILIA", -round(rng.uniform(14, 30), 2)))
    for nome in rng.sample(["CARLOS F", "AUTO ELETRICA JR", "MARCENARIA LIMA", "MANICURE LU", "PEDRO H"], k=rng.randint(2, 3)):
        dia = rng.randint(1, 28)
        itau.append((d(dia), f"PIX TRANSF {nome} {dia:02d}/{m}", -round(rng.uniform(40, 360), 2)))
    for nome in rng.sample(["CAFE DO CENTRO", "BARBEARIA DOM", "SORVETERIA GELATO", "FEIRA ORGANICA"], k=rng.randint(1, 3)):
        itau.append((d(rng.randint(1, 28)), f"PIX QR CODE DINAMICO {nome}", -round(rng.uniform(18, 95), 2)))

    bradesco: list[tuple[date, str, float]] = [
        (d(26), "TRANSF SALDO C/SAL P/CC", SALARIO_BEATRIZ),
        (d(27), "PIX ENVIADO", -DEPOSITO_ITAU),
        (d(28), "PIX ENVIADO", -DEPOSITO_BB),
        (d(2), "RENTAB.INVEST FACILCRED*", round(rng.uniform(0.02, 0.3), 2)),
    ]
    for _ in range(rng.randint(2, 4)):
        bradesco.append((d(rng.randint(1, 28)), "PIX ENVIADO", -round(rng.uniform(21, 180) + 0.37, 2)))

    bb: list[tuple[date, str, float]] = [
        (d(28), f"Pix - Recebido {d(28):%d}/{m} 08:15 12345678900 BEATRIZ LIMA", DEPOSITO_BB),
        (d(28), "Aplicação Poupança", -2100.00),
        (d(3), f"Pix - Enviado {d(3):%d}/{m} 09:40 11122233344 PET SHOP AMIGO", -round(rng.uniform(60, 180), 2)),
        (d(11), f"Pix - Enviado {d(11):%d}/{m} 18:20 55566677788 ACADEMIA FORMA", -189.90),
        (d(18), f"Pix - Enviado {d(18):%d}/{m} 12:05 99988877766 MERCEARIA DA ESQUINA", -round(rng.uniform(40, 150), 2)),
    ]
    if mes.month % 3 == 0:
        bb.append((d(21), "Transferido da Poupança", 650.00))
    if mes == hoje_mes and hoje.day > 1:  # todos os extratos chegam até ontem, como num uso em dia
        ontem = date.fromordinal(hoje.toordinal() - 1)
        itau.append((ontem, "ESTAC SHOPPING BRASILIA", -22.00))
        bradesco.append((ontem, "PIX ENVIADO", -43.27))
        bb.append((ontem, f"Pix - Enviado {ontem:%d}/{m} 17:30 99988877766 MERCEARIA DA ESQUINA", -61.40))
    movs = {"itau": itau, "bradesco": bradesco, "bb": bb}
    return {b: sorted([x for x in l if x[0] < hoje], key=lambda x: x[0]) for b, l in movs.items()}


def _xlsx_itau(lancs: list[tuple[date, str, float]], saldo0: float, inicio: date, hoje: date,
               futuros: list[tuple[date, str, float]]) -> tuple[bytes, float]:
    wb = Workbook()
    ws = wb.active
    ws.title = "Lançamentos"
    ws.append(["Logotipo Banco Exemplo"])
    ws.append(["Atualização:", f"{hoje:%d/%m/%Y} às 10:00:00"])
    ws.append(["Nome:", "MARCOS ANDRADE"])
    ws.append(["Agência:", 1234])
    ws.append(["Conta:", "01234-5"])
    ws.append([])
    ws.append(["Lançamentos"])
    ws.append([])
    ws.append(["data", "lançamento", "ag./origem", "valor (R$)", "saldos (R$)"])
    ws.append(["lançamentos"])
    ws.append([f"{date.fromordinal(inicio.toordinal() - 1):%d/%m/%Y}", "SALDO ANTERIOR", None, None, round(saldo0, 2)])
    saldo = saldo0
    for i, (dia, desc, v) in enumerate(lancs):
        saldo = round(saldo + v, 2)
        ws.append([f"{dia:%d/%m/%Y}", desc, None, v, None])
        if i + 1 == len(lancs) or lancs[i + 1][0] != dia:
            ws.append([f"{dia:%d/%m/%Y}", "SALDO TOTAL DISPONÍVEL DIA", None, None, saldo])
    if futuros:
        ws.append(["lançamentos futuros"])
        ws.append(["saídas futuras"])
        for dia, desc, v in futuros:
            ws.append([f"{dia:%d/%m/%Y}", desc, None, v, None])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), saldo


def _csv_bradesco(lancs: list[tuple[date, str, float]], saldo0: float, ate: date) -> tuple[bytes, float]:
    linhas, saldo = [], saldo0
    for i, (dia, desc, v) in enumerate(lancs, start=1):
        saldo = round(saldo + v, 2)
        cred, deb = (_fmt(v), " ") if v > 0 else (" ", _fmt(-v))
        linhas.append(f"{dia:%d/%m/%Y};{desc};{i};{cred};{deb};{_fmt(saldo)}")
    texto = [
        "Extrato de: Ag: 1234 | Conta: 55555-0;;;;;",
        "Data;Histórico;Docto.;Crédito (R$);Débito (R$);Saldo (R$)",
        *linhas,
        ";;;;;",
        f"Os dados acima tem como base {ate:%d/%m/%Y} e estão sujeitos a alterações.;;;;;",
        "Lançamentos periódicos;;;;;",
        ";;Total;0,00;0,00;0,00;",
    ]
    return "\r\n".join(texto).encode("utf-8-sig"), saldo


def _csv_bb(lancs: list[tuple[date, str, float]], saldo0: float, inicio: date, fim: date) -> tuple[bytes, float]:
    anterior = date.fromordinal(inicio.toordinal() - 1)
    linhas = ['"Data","Lançamento","Detalhes","N° documento","Valor","Tipo Lançamento"',
              f'"{anterior:%d/%m/%Y}","Saldo Anterior","","","{_fmt(saldo0)}",""']
    saldo = saldo0
    for i, (dia, desc, v) in enumerate(lancs):
        saldo = round(saldo + v, 2)
        partes = re.match(r"^(Pix - (?:Recebido|Enviado)|Aplicação Poupança|Transferido da Poupança)\s*(.*)$", desc)
        lanc, detalhe = (partes.group(1), partes.group(2)) if partes else (desc, "")
        linhas.append(f'"{dia:%d/%m/%Y}","{lanc}","{detalhe}","{i + 1}","{_fmt(v)}","{"Entrada" if v > 0 else "Saída"}"')
        if i + 1 == len(lancs) or lancs[i + 1][0] != dia:
            linhas.append(f'"{dia:%d/%m/%Y}","Saldo do dia","","","{_fmt(saldo)}",""')
    linhas.append(f'"{fim:%d/%m/%Y}","S A L D O","","","{_fmt(saldo)}",""')
    return "\r\n".join(linhas).encode("latin-1"), saldo


SALDO_MINIMO = {"itau": 1200.0, "bradesco": 700.0, "bb": 400.0}  # o ponto mais baixo de cada conta no histórico


def _saldos_iniciais(movs_por_mes: dict[date, dict[str, list[tuple[date, str, float]]]]) -> dict[str, float]:
    """Saldo de partida de cada banco, tal que ele nunca fique abaixo do mínimo: o demo não tem conta no vermelho."""
    saida = {}
    for banco, minimo in SALDO_MINIMO.items():
        acumulado, menor = 0.0, 0.0
        for mes in sorted(movs_por_mes):
            for _, _, v in movs_por_mes[mes][banco]:
                acumulado += v
                menor = min(menor, acumulado)
        saida[banco] = round(minimo - menor, 2)
    return saida


# ---- categorias e regras ---------------------------------------------------------------------------------


def _categorias_cartao(s: Session) -> None:
    ids: dict[str, int] = {}
    for cat, pai, regra, desc, *_ in COMPRAS:
        if cat not in ids:
            ids[cat] = criar_categoria(s, cat, pai_id=ids.get(pai) if pai else None, escopo=CARTAO).id
    ids["Viagem"] = criar_categoria(s, "Viagem", escopo=CARTAO).id
    feitas: set[str] = set()
    for cat, pai, regra, desc, *_ in COMPRAS:
        if regra and regra not in feitas:
            feitas.add(regra)
            criar_regra(s, regra, ids[cat], "contem", prioridade=100, escopo=CARTAO)
    for regra, cat in REGRAS_PARCELADOS:
        criar_regra(s, regra, ids[cat], "contem", prioridade=100, escopo=CARTAO)


CATEGORIAS_CONTA = [  # (nome, pai)
    ("Salário Marcos", None), ("Salário Beatriz", None), ("Reembolso Saúde", None), ("Rendimentos", None),
    ("Casa", None), ("Aluguel", "Casa"), ("Condomínio", "Casa"), ("Energia", "Casa"), ("Internet", "Casa"),
    ("Diarista", "Casa"), ("IPTU", "Casa"), ("Saúde", None), ("Previdência", None), ("Tarifas e impostos", None),
    ("Alimentação", None), ("Transporte", None), ("Carro", None), ("Pets", None), ("Lazer", None),
    ("Cuidados pessoais", None),
]
REGRAS_CONTA = [  # (padrão, categoria, valor mínimo)
    ("pix transf marcos", "Salário Marcos", 0.01), ("transf saldo c/sal", "Salário Beatriz", 0.01),
    ("reembolso unimed", "Reembolso Saúde", None), ("rend pago", "Rendimentos", None),
    ("rentab.invest", "Rendimentos", None), ("imobiliaria sol", "Aluguel", None), ("condominio", "Condomínio", None),
    ("enel", "Energia", None), ("da claro", "Internet", None), ("joana d", "Diarista", None), ("iptu", "IPTU", None),
    ("unimed saude", "Saúde", None), ("vgbl", "Previdência", None), ("pacote de servicos", "Tarifas e impostos", None),
    ("paes e d", "Alimentação", None), ("mercearia", "Alimentação", None), ("estac", "Transporte", None),
    ("seguro auto", "Carro", None), ("pet shop", "Pets", None), ("academia", "Lazer", None),
    ("cafe do centro", "Alimentação", None), ("sorveteria", "Alimentação", None), ("feira organica", "Alimentação", None),
    ("barbearia", "Cuidados pessoais", None), ("manicure", "Cuidados pessoais", None),
]


def _categorias_conta(s: Session) -> dict[str, int]:
    ids: dict[str, int] = {}
    for nome, pai in CATEGORIAS_CONTA:
        ids[nome] = criar_categoria(s, nome, pai_id=ids.get(pai) if pai else None, escopo=CONTA).id
    for padrao, cat, vmin in REGRAS_CONTA:
        criar_regra(s, padrao, ids[cat], "contem", prioridade=100, valor_min=vmin, escopo=CONTA)
    return ids


# ---- planejamento ----------------------------------------------------------------------------------------


def _planejamento(s: Session, hoje: date, ultima_fatura: date, ids_conta: dict[str, int], ids_cartao: dict[str, int]) -> None:
    hoje_mes = hoje.replace(day=1)
    inicio = mes_mais(hoje_mes, -HISTORICO_MESES)
    reaj = mes_mais(hoje_mes, -REAJUSTE_EM)
    ms = SALARIO_MARCOS[0] + SALARIO_MARCOS[1]
    pl.criar_receita(s, "Salário Marcos", ms, inicio, mes_mais(reaj, -1))
    pl.criar_receita(s, "Salário Marcos", round(ms * REAJUSTE_MARCOS, 2), reaj)
    pl.criar_receita(s, "Salário Beatriz", SALARIO_BEATRIZ, inicio)
    pl.criar_receita(s, "1/3 de férias: Salário Marcos", round(ms * REAJUSTE_MARCOS / 3, 2), mes_mais(hoje_mes, 4), eventual=True)
    pl.criar_receita(s, "Plantão de Beatriz", 1800.0, mes_mais(hoje_mes, 2), eventual=True)

    for nome in ("Casa", "Saúde", "Previdência"):
        pl.definir_papel(s, "conta", ids_conta[nome], "recorrente")
    for nome in ("Alimentação", "Transporte", "Pets", "Lazer"):
        pl.definir_papel(s, "conta", ids_conta[nome], "media")
    pl.definir_papel(s, "conta", ids_conta["IPTU"], "ignorar")
    pl.definir_papel(s, "conta", ids_conta["Carro"], "ignorar")
    for nome in ("Alimentação", "Transporte", "Saúde", "Lazer", "Compras online", "Pets", "Educação"):
        pl.definir_papel(s, "cartao", ids_cartao[nome], "media")
    pl.definir_papel(s, "cartao", ids_cartao["Viagem"], "ignorar")

    pl.salvar_parametros(
        s, horizonte=12, janela_meses=6, incluir_novos_parcelamentos=True, reserva_minima=5000,
        aporte_poupanca=1500, aporte_reserva=500, rendimento_poupanca=0.55, rendimento_reserva=0.55,
    )
    for i in range(6):  # saldos informados mês a mês: poupança de Marcos e reserva da Beatriz
        pl.registrar_saldo(s, mes_mais(hoje_mes, i - 5), 31200 + 2100 * i, 18400 + 520 * i)
    pl.definir_aporte(s, mes_mais(hoje_mes, 2), 4000, None)
    pl.informar_fatura(s, mes_mais(ultima_fatura, 1), 7250.0)

    viagem = pl.criar_cenario(s, "Viagem de férias")
    pl.adicionar_item(s, viagem.id, "Passagens", 4800, mes_mais(hoje_mes, 2), pagamento="cartao", parcelas=3)
    pl.adicionar_item(s, viagem.id, "Hospedagem", 3600, mes_mais(hoje_mes, 3))
    carro = pl.criar_cenario(s, "Trocar o carro")
    pl.adicionar_item(s, carro.id, "Entrada do carro", 25000, mes_mais(hoje_mes, 8))
    pl.adicionar_item(s, carro.id, "Venda do carro atual", 18000, mes_mais(hoje_mes, 8), tipo="receita")
    pl.definir_cenario_ativo(s, carro.id, False)

    pl.salvar_casa(s, ParametrosCasa(
        valor_imovel=620000, fgts=48000, fgts_deposito_mensal=1100, fgts_conjuge=31000,
        fgts_conjuge_deposito_mensal=700, parcela_maxima=5800, anos=30, sistema="SAC", primeiro_imovel=True,
        folga=5000, selic_aa=13.75, usar_reserva=True,
    ))

    # saídas únicas ficam fora das médias
    pl.marcar_pontuais(s, "conta", [
        l.id for l in s.exec(select(LancamentoConta))
        if "iptu" in l.descricao_normalizada or "seguro auto" in l.descricao_normalizada
    ])


# ---- entrada ----------------------------------------------------------------------------------------------


@dataclass
class ResumoDemo:
    faturas: int
    extratos: int
    lancamentos_cartao: int
    lancamentos_conta: int


def popular(session: Session, hoje: date | None = None, definir_titulares: bool = True) -> ResumoDemo:
    """Preenche um banco vazio com os dados do demo. Nunca use num banco com dados reais."""
    if session.exec(select(Transacao.id)).first() or session.exec(select(LancamentoConta.id)).first():
        raise RuntimeError("O demo só preenche um banco vazio.")
    if definir_titulares:
        os.environ["TITULARES"] = NOMES
    hoje = hoje or date.today()
    rng = random.Random(SEMENTE)
    hoje_mes = hoje.replace(day=1)
    ultima = hoje_mes if hoje.day >= 7 else mes_mais(hoje_mes, -1)  # a fatura do mês vence dia 6
    meses = [mes_mais(ultima, -i) for i in range(HISTORICO_MESES - 1, -1, -1)]

    _categorias_cartao(session)
    ids_cartao = {c.nome: c.id for c in session.exec(select(CARTAO.Categoria))}
    ids_conta = _categorias_conta(session)

    # faturas: o total vem do que foi gerado; um mês com crédito descontado no pagamento e outro com
    # crédito que abate o total (os dois jeitos do banco)
    credito_a, credito_b = meses[-3], meses[-6]
    totais: dict[date, float] = {}
    pagos: dict[date, float] = {}
    anterior: float | None = None
    for mes in meses:
        credito = ("Pg *Drogaraia", 45.0) if mes == credito_a else (
            ("Cancelamento Parcial De Compra", 120.0) if mes == credito_b else None)
        linhas = _fatura(mes, rng, hoje_mes, anterior, credito)
        compras = round(sum(l.valor for l in linhas if l.valor > 0), 2)
        total = round(compras - (credito[1] if mes == credito_b else 0.0), 2)
        importar_fatura(session, _xlsx_fatura(mes, linhas, total), f"fatura_{mes:%Y_%m}.xlsx")
        totais[mes] = total
        pagos[mes] = round(total - (credito[1] if mes == credito_a else 0.0), 2)
        anterior = pagos[mes]

    # extratos, de três em três meses por banco
    meses_extrato = meses + ([hoje_mes] if hoje_mes not in meses else [])  # o extrato cobre o mês corrente
    movs_por_mes = {mes: _movimentos(mes, hoje, rng, hoje_mes, pagos) for mes in meses_extrato}
    saldos = _saldos_iniciais(movs_por_mes)
    n_extratos = 0
    for i in range(0, len(meses_extrato), 3):
        grupo = meses_extrato[i:i + 3]
        ultimo_grupo = i + 3 >= len(meses_extrato)
        inicio = grupo[0]
        # o último arquivo vai até ontem; os outros, até o fim do último mês do grupo
        fim = date.fromordinal((hoje if ultimo_grupo else mes_mais(grupo[-1], 1)).toordinal() - 1)
        for banco in ("itau", "bradesco", "bb"):
            lancs = sorted([x for mes in grupo for x in movs_por_mes[mes][banco]], key=lambda x: x[0])
            if not lancs:
                continue
            if banco == "itau":
                futuros = [(date.fromordinal(hoje.toordinal() + k), desc, v) for k, desc, v in (
                    (3, "DA CLARO S.A. 560367350", -129.90), (6, "PAG BOLETO UNIMED SAUDE", -1280.00),
                    (9, "PAG BOLETO IMOBILIARIA SOL", -4150.00))] if ultimo_grupo else []
                conteudo, saldos[banco] = _xlsx_itau(lancs, saldos[banco], inicio, hoje, futuros)
                nome = f"itau_{inicio:%Y_%m}.xlsx"
            elif banco == "bradesco":
                conteudo, saldos[banco] = _csv_bradesco(lancs, saldos[banco], fim)
                nome = f"bradesco_{inicio:%Y_%m}.csv"
            else:
                conteudo, saldos[banco] = _csv_bb(lancs, saldos[banco], inicio, fim)
                nome = f"bb_{inicio:%Y_%m}.csv"
            importar_extrato(session, conteudo, nome)
            n_extratos += 1

    # mostra Classificar: um lançamento escolhido à mão (a regra nunca o sobrescreve)
    sem = [t for t in session.exec(select(Transacao).where(Transacao.categoria_id.is_(None)))]
    for t in sem:
        if "chaveiro" in t.descricao_normalizada:
            classificar_manual(session, [t.id], ids_cartao["Casa"], escopo=CARTAO)
            break
    aplicar_regras(session, escopo=CARTAO)
    aplicar_regras(session, escopo=CONTA)

    _planejamento(session, hoje, ultima, ids_conta, ids_cartao)
    return ResumoDemo(
        len(meses), n_extratos,
        len(list(session.exec(select(Transacao.id)))), len(list(session.exec(select(LancamentoConta.id)))),
    )

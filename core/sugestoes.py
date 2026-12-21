"""Sugestão automática de categoria por similaridade de texto (módulo 5).

Para cada descrição ainda sem categoria, procura as descrições parecidas entre as já
classificadas (por você ou por regra) e vota na categoria delas. Sem dependências externas.

Similaridade: cosseno sobre TF-IDF de trigramas de caracteres + palavras (peso dobrado) +
prefixo de adquirente ('ifd*', 'mp*'). Os trigramas toleram sufixos variáveis
('... brasilia', '... 11'); o prefixo é ambíguo (mp* é streaming e dentista), então a votação
entre vizinhos decide e a confiança cai quando eles discordam. A sugestão é só uma sugestão: nada é gravado aqui.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from sqlmodel import Session, select

from core.escopo import CARTAO, Escopo
from core.models import Extrato

LIMIAR_PADRAO = 0.25
VIZINHOS_PADRAO = 5
PESO_PALAVRA = 2.0
PESO_PREFIXO = 3.0  # prefixo de adquirente ('ifd*', 'mp*', 'dl*')
# Descrições que não dizem quem recebeu ou pagou: lançamentos iguais no texto podem ser coisas
# diferentes, então a sugestão delas não deve vir aceita por padrão.
_GENERICAS = ("pix enviado", "pix recebido", "pix qr code", "pagto eletron")


def descricao_generica(descricao_normalizada: str) -> bool:
    return descricao_normalizada.startswith(_GENERICAS)


@dataclass(frozen=True)
class SemSugestao:
    descricao: str  # descrição normalizada
    exemplo: str  # descrição original de um dos lançamentos
    quantidade: int
    total: float
    transacao_ids: tuple[int, ...]
    data_recente: date | None = None  # data de compra mais recente do grupo


@dataclass(frozen=True)
class Sugestao:
    descricao: str  # descrição normalizada (agrupa lançamentos iguais)
    categoria_id: int
    confianca: float  # 0–1: similaridade do melhor vizinho × concordância entre vizinhos
    parecido_com: str  # descrição já classificada mais próxima
    transacao_ids: tuple[int, ...]
    data_recente: date | None = None  # data de compra mais recente entre os lançamentos do grupo
    total: float = 0.0  # soma dos valores dos lançamentos do grupo


def _caracteristicas(texto: str) -> Counter:
    t = re.sub(r"\s*\*\s*", "*", texto.lower())
    t = re.sub(r"\d+", "#", t)  # números (lojas, parcelas) variam e não identificam
    f: Counter = Counter()
    cheio = f"  {t} "
    for i in range(len(cheio) - 2):
        f[cheio[i : i + 3]] += 1
    for palavra in re.findall(r"[a-z#]+", t):
        if len(palavra) >= 2:
            f["w:" + palavra] += PESO_PALAVRA
    if m := re.match(r"^([a-z]{2,10})\*", t):
        f["p:" + m.group(1)] += PESO_PREFIXO
    return f


def _vetores(textos: list[str]) -> list[dict[str, float]]:
    feats = [_caracteristicas(t) for t in textos]
    df: Counter = Counter()
    for f in feats:
        df.update(f.keys())
    n = len(feats)
    vetores = []
    for f in feats:
        v = {k: c * (math.log((1 + n) / (1 + df[k])) + 1) for k, c in f.items()}
        norma = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vetores.append({k: x / norma for k, x in v.items()})
    return vetores


def _cosseno(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(k, 0.0) for k, x in a.items())


def calcular_sugestoes(
    rotulados: list[tuple[str, int]],
    candidatos: list[str],
    limiar: float = LIMIAR_PADRAO,
    vizinhos: int = VIZINHOS_PADRAO,
) -> dict[str, tuple[int, float, str]]:
    """Função pura. `rotulados`: (descrição, categoria_id); `candidatos`: descrições sem categoria.

    Devolve {descrição_candidata: (categoria_id, confiança, descrição_parecida)} só para os
    candidatos cuja melhor similaridade atinge o limiar.
    """
    if not rotulados or not candidatos:
        return {}
    por_desc: dict[str, Counter] = defaultdict(Counter)  # descrição → votos por categoria
    for desc, cat in rotulados:
        por_desc[desc][cat] += 1
    descs = list(por_desc)
    unicos = list(dict.fromkeys(candidatos))
    vetores = _vetores(descs + unicos)
    v_rot, v_cand = vetores[: len(descs)], vetores[len(descs) :]

    saida = {}
    for cand, vc in zip(unicos, v_cand):
        sims = sorted(
            ((_cosseno(vc, vr), d) for vr, d in zip(v_rot, descs)), reverse=True
        )[:vizinhos]
        sims = [(s, d) for s, d in sims if s >= limiar]
        if not sims:
            continue
        pontos: Counter = Counter()
        melhor_por_cat: dict[int, tuple[float, str]] = {}
        for s, d in sims:
            for cat, qtd in por_desc[d].items():
                pontos[cat] += s * (qtd / sum(por_desc[d].values()))
                if cat not in melhor_por_cat or s > melhor_por_cat[cat][0]:
                    melhor_por_cat[cat] = (s, d)
        cat, ponto = pontos.most_common(1)[0]
        concordancia = ponto / sum(pontos.values())
        s_max, parecido = melhor_por_cat[cat]
        saida[cand] = (cat, round(min(1.0, s_max) * concordancia, 3), parecido)
    return saida


def sugerir_categorias(
    session: Session, limiar: float = LIMIAR_PADRAO, vizinhos: int = VIZINHOS_PADRAO, escopo: Escopo = CARTAO
) -> list[Sugestao]:
    """Sugestões para todas as transações sem categoria (exceto pagamentos), agrupadas por descrição.

    Ordenadas da maior para a menor confiança. Só sugere categorias ativas.
    """
    ativas = {c.id for c in session.exec(select(escopo.Categoria).where(escopo.Categoria.ativa == True))}  # noqa: E712
    todas = list(session.exec(select(escopo.Item).where(escopo.classificavel())))
    rotulados = [(t.descricao_normalizada, t.categoria_id) for t in todas if t.categoria_id in ativas]
    sem = [t for t in todas if t.categoria_id is None]
    ids_por_desc: dict[str, list[int]] = defaultdict(list)
    recente_por_desc: dict[str, date] = {}
    total_por_desc: dict[str, float] = defaultdict(float)
    for t in sem:
        ids_por_desc[t.descricao_normalizada].append(t.id)
        total_por_desc[t.descricao_normalizada] += float(t.valor)
        d = recente_por_desc.get(t.descricao_normalizada)
        data_t = getattr(t, escopo.campo_data)
        if d is None or data_t > d:
            recente_por_desc[t.descricao_normalizada] = data_t

    achados = calcular_sugestoes(rotulados, list(ids_por_desc), limiar, vizinhos)
    sugestoes = [
        Sugestao(desc, cat, conf, parecido, tuple(ids_por_desc[desc]), recente_por_desc[desc], round(total_por_desc[desc], 2))
        for desc, (cat, conf, parecido) in achados.items()
        if cat in ativas
    ]
    return sorted(sugestoes, key=lambda s: (-s.confianca, s.descricao))


def sem_sugestao(session: Session, sugestoes: list[Sugestao], escopo: Escopo = CARTAO) -> list[SemSugestao]:
    """Lançamentos sem categoria que não receberam nenhuma sugestão, agrupados por descrição.

    Maior total primeiro. Juntando com `sugestoes`, cobre todos os lançamentos sem categoria
    (exceto pagamentos da fatura anterior).
    """
    com_sugestao = {i for x in sugestoes for i in x.transacao_ids}
    grupos: dict[str, list] = defaultdict(list)
    q = select(escopo.Item).where(escopo.classificavel(), escopo.Item.categoria_id == None)  # noqa: E711
    for t in session.exec(q):
        if t.id not in com_sugestao:
            grupos[t.descricao_normalizada].append(t)
    saida = []
    for d, ts in grupos.items():
        ts = sorted(ts, key=lambda t: (getattr(t, escopo.campo_data), t.id), reverse=True)  # mais recente primeiro
        saida.append(
            SemSugestao(
                descricao=d,
                exemplo=ts[0].descricao_original,
                quantidade=len(ts),
                total=round(sum(float(t.valor) for t in ts), 2),
                transacao_ids=tuple(t.id for t in ts),
                data_recente=getattr(ts[0], escopo.campo_data),
            )
        )
    return sorted(saida, key=lambda x: (-x.total, x.descricao))


@dataclass(frozen=True)
class ItemDoGrupo:
    id: int
    data: date
    descricao: str
    valor: float
    origem: str  # banco (conta) ou "parcela" (cartão, ex.: "3/12"; vazio se à vista)


def detalhar(session: Session, ids: tuple[int, ...], escopo: Escopo = CARTAO) -> list[ItemDoGrupo]:
    """Os lançamentos de um grupo, um a um, do mais recente para o mais antigo."""
    itens = list(session.exec(select(escopo.Item).where(escopo.Item.id.in_(ids))))
    bancos = dict(session.exec(select(Extrato.id, Extrato.banco)).all()) if escopo.nome == "conta" else {}

    def origem(t) -> str:
        if escopo.nome == "conta":
            return bancos[t.extrato_id]
        return f"{t.parcela_atual}/{t.parcela_total}" if t.parcela_total else ""

    itens.sort(key=lambda t: (getattr(t, escopo.campo_data), t.id), reverse=True)
    return [
        ItemDoGrupo(t.id, getattr(t, escopo.campo_data), t.descricao_original, float(t.valor), origem(t))
        for t in itens
    ]

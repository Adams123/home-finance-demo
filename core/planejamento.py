"""Planejamento: configuração (receitas, premissas, poupança, cenários) e carga dos dados da previsão.

Sem dependência de Streamlit. O cálculo em si fica em `core.previsao` (função pura).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pandas as pd
from sqlmodel import Session, select

from core.consultas_conta import extratos_por_conta, mais_recente
from core.casa import ParametrosCasa
from core.models import (
    PrevCasa,
    PrevFatura,
    Categoria, CategoriaConta, Cenario, CenarioItem, Importacao, LancamentoConta,
    PrevAporte, PrevParametros, PrevPontual, PrevPremissa, PrevReceita, PrevSaldoPoupanca, Transacao,
)
from core.previsao import (
    DadosPrevisao, ItemCenario, METODOS, PAPEIS, Parametros, Premissa, Receita, janela,
)


class PlanejamentoInvalido(ValueError):
    """Dado de planejamento rejeitado (valor negativo, papel inválido, nome repetido...)."""


class SemExtrato(PlanejamentoInvalido):
    """Não há extrato importado: não existe saldo de partida para a previsão."""


def primeiro_dia(d: date) -> date:
    return d.replace(day=1)


def _dec(v, nome: str = "Valor") -> Decimal:
    try:
        return Decimal(str(v)).quantize(Decimal("0.01"))
    except Exception as e:
        raise PlanejamentoInvalido(f"{nome} inválido: {v!r}.") from e


# ---- parâmetros --------------------------------------------------------------------------------


def _linha_parametros(session: Session) -> PrevParametros:
    p = session.get(PrevParametros, 1)
    if p is None:
        p = PrevParametros(id=1)
        session.add(p)
        session.commit()
        session.refresh(p)
    return p


def obter_parametros(session: Session) -> Parametros:
    p = _linha_parametros(session)
    return Parametros(
        horizonte=p.horizonte, janela_meses=p.janela_meses, metodo=p.metodo,
        incluir_novos_parcelamentos=p.incluir_novos_parcelamentos, descontar_aportes=p.descontar_aportes,
        reserva_minima=float(p.reserva_minima), aporte_poupanca=float(p.aporte_poupanca),
        aporte_reserva=float(p.aporte_reserva), rendimento_poupanca=float(p.rendimento_poupanca),
        rendimento_reserva=float(p.rendimento_reserva),
    )


def salvar_parametros(session: Session, **campos) -> Parametros:
    """Atualiza só os campos informados (ex.: janela_meses=6, metodo='mediana')."""
    p = _linha_parametros(session)
    if "metodo" in campos and campos["metodo"] not in METODOS:
        raise PlanejamentoInvalido(f"Método inválido: {campos['metodo']!r}.")
    if campos.get("horizonte") is not None and not 1 <= int(campos["horizonte"]) <= 60:
        raise PlanejamentoInvalido("O horizonte deve ficar entre 1 e 60 meses.")
    if campos.get("janela_meses") is not None and int(campos["janela_meses"]) < 1:
        raise PlanejamentoInvalido("A janela deve ter pelo menos 1 mês (ou 'toda a base').")
    for nome, valor in campos.items():
        if not hasattr(p, nome) or nome == "id":
            raise PlanejamentoInvalido(f"Parâmetro desconhecido: {nome}.")
        if nome in ("reserva_minima", "aporte_poupanca", "aporte_reserva", "rendimento_poupanca", "rendimento_reserva"):
            valor = Decimal(str(valor or 0))
        setattr(p, nome, valor)
    session.add(p)
    session.commit()
    return obter_parametros(session)


# ---- receitas ----------------------------------------------------------------------------------


def listar_receitas(session: Session, eventual: bool | None = None) -> list[PrevReceita]:
    q = select(PrevReceita).order_by(PrevReceita.eventual, PrevReceita.mes_inicio, PrevReceita.id)
    if eventual is not None:
        q = q.where(PrevReceita.eventual == eventual)
    return list(session.exec(q))


def criar_receita(
    session: Session, nome: str, valor, mes_inicio: date, mes_fim: date | None = None, eventual: bool = False
) -> PrevReceita:
    nome = (nome or "").strip()
    if not nome:
        raise PlanejamentoInvalido("Dê um nome à receita.")
    v = _dec(valor)
    if v <= 0:
        raise PlanejamentoInvalido("O valor da receita deve ser maior que zero.")
    inicio = primeiro_dia(mes_inicio)
    fim = None if eventual or mes_fim is None else primeiro_dia(mes_fim)
    if fim is not None and fim < inicio:
        raise PlanejamentoInvalido("O mês final não pode ser anterior ao inicial.")
    r = PrevReceita(nome=nome, valor=v, mes_inicio=inicio, mes_fim=fim, eventual=eventual)
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def editar_receita(
    session: Session, receita_id: int, *, nome=None, valor=None, mes_inicio=None, mes_fim="__nao__", ativa=None
) -> PrevReceita:
    r = session.get(PrevReceita, receita_id)
    if r is None:
        raise PlanejamentoInvalido(f"Receita {receita_id} não existe.")
    if nome is not None:
        if not nome.strip():
            raise PlanejamentoInvalido("Dê um nome à receita.")
        r.nome = nome.strip()
    if valor is not None:
        v = _dec(valor)
        if v <= 0:
            raise PlanejamentoInvalido("O valor da receita deve ser maior que zero.")
        r.valor = v
    if mes_inicio is not None:
        r.mes_inicio = primeiro_dia(mes_inicio)
    if mes_fim != "__nao__":
        r.mes_fim = None if (mes_fim is None or r.eventual) else primeiro_dia(mes_fim)
    if r.mes_fim is not None and r.mes_fim < r.mes_inicio:
        raise PlanejamentoInvalido("O mês final não pode ser anterior ao inicial.")
    if ativa is not None:
        r.ativa = ativa
    session.add(r)
    session.commit()
    return r


def excluir_receita(session: Session, receita_id: int) -> None:
    r = session.get(PrevReceita, receita_id)
    if r is not None:
        session.delete(r)
        session.commit()


# ---- premissas (papel das categorias) ----------------------------------------------------------


def listar_premissas(session: Session, origem: str | None = None) -> list[PrevPremissa]:
    q = select(PrevPremissa).order_by(PrevPremissa.origem, PrevPremissa.categoria_id)
    if origem:
        q = q.where(PrevPremissa.origem == origem)
    return list(session.exec(q))


def definir_papel(
    session: Session, origem: str, categoria_id: int, papel: str | None, valor_override=None
) -> PrevPremissa | None:
    """Define o papel da categoria. `papel=None` ou 'ignorar' sem valor remove a premissa."""
    if origem not in ("conta", "cartao"):
        raise PlanejamentoInvalido(f"Origem inválida: {origem!r}.")
    atual = session.exec(
        select(PrevPremissa).where(PrevPremissa.origem == origem, PrevPremissa.categoria_id == categoria_id)
    ).first()
    if papel is None:
        if atual:
            session.delete(atual)
            session.commit()
        return None
    if papel not in PAPEIS:
        raise PlanejamentoInvalido(f"Papel inválido: {papel!r} (use {', '.join(PAPEIS)}).")
    ov = None if valor_override in (None, "") else _dec(valor_override, "Valor fixo")
    if ov is not None and ov < 0:
        raise PlanejamentoInvalido("O valor fixo não pode ser negativo.")
    if atual is None:
        atual = PrevPremissa(origem=origem, categoria_id=categoria_id, papel=papel, valor_override=ov)
    else:
        atual.papel, atual.valor_override = papel, ov
    session.add(atual)
    session.commit()
    return atual


# ---- poupança e reserva ------------------------------------------------------------------------


def _upsert_mensal(session: Session, modelo, mes: date, poupanca, reserva):
    mes = primeiro_dia(mes)
    reg = session.exec(select(modelo).where(modelo.mes == mes)).first()
    p = None if poupanca in (None, "") else _dec(poupanca, "Poupança")
    r = None if reserva in (None, "") else _dec(reserva, "Reserva")
    if p is None and r is None:
        if reg:
            session.delete(reg)
            session.commit()
        return None
    if reg is None:
        reg = modelo(mes=mes)
    reg.poupanca, reg.reserva = p, r
    session.add(reg)
    session.commit()
    return reg


def registrar_saldo(session: Session, mes: date, poupanca, reserva) -> PrevSaldoPoupanca | None:
    """Saldo do mês (um registro por mês). Campo vazio mantém o que já estava salvo no mês; os dois
    vazios removem o registro."""
    vazios = [v in (None, "") for v in (poupanca, reserva)]
    if any(vazios) and not all(vazios):
        atual = session.exec(select(PrevSaldoPoupanca).where(PrevSaldoPoupanca.mes == primeiro_dia(mes))).first()
        if atual:
            poupanca = atual.poupanca if vazios[0] else poupanca
            reserva = atual.reserva if vazios[1] else reserva
    return editar_saldo(session, mes, poupanca, reserva)


def editar_saldo(session: Session, mes: date, poupanca, reserva) -> PrevSaldoPoupanca | None:
    """Substitui o registro do mês exatamente pelo informado (vazio apaga aquele valor)."""
    for v in (poupanca, reserva):
        if v not in (None, "") and _dec(v) < 0:
            raise PlanejamentoInvalido("O saldo não pode ser negativo.")
    return _upsert_mensal(session, PrevSaldoPoupanca, mes, poupanca, reserva)


def listar_saldos(session: Session) -> list[PrevSaldoPoupanca]:
    return list(session.exec(select(PrevSaldoPoupanca).order_by(PrevSaldoPoupanca.mes)))


def definir_aporte(session: Session, mes: date, poupanca, reserva) -> PrevAporte | None:
    """Aporte planejado só daquele mês (substitui o aporte padrão). Vazio remove o ajuste."""
    return _upsert_mensal(session, PrevAporte, mes, poupanca, reserva)


def listar_aportes(session: Session) -> list[PrevAporte]:
    return list(session.exec(select(PrevAporte).order_by(PrevAporte.mes)))


def saldos_atuais(session: Session) -> tuple[float, float]:
    """Último saldo informado de cada um (podem ser de meses diferentes)."""
    saldos = listar_saldos(session)
    p = next((float(s.poupanca) for s in reversed(saldos) if s.poupanca is not None), 0.0)
    r = next((float(s.reserva) for s in reversed(saldos) if s.reserva is not None), 0.0)
    return p, r


# ---- fatura em aberto ---------------------------------------------------------------------------


def informar_fatura(session: Session, mes: date, valor) -> None:
    """Total da fatura em aberto do mês. Vazio ou zero remove."""
    mes = primeiro_dia(mes)
    reg = session.exec(select(PrevFatura).where(PrevFatura.mes == mes)).first()
    v = None if valor in (None, "") else _dec(valor, "Valor da fatura")
    if v is not None and v < 0:
        raise PlanejamentoInvalido("O valor da fatura não pode ser negativo.")
    if not v:
        if reg:
            session.delete(reg)
    else:
        reg = reg or PrevFatura(mes=mes, valor=v)
        reg.valor = v
        session.add(reg)
    session.commit()


def listar_faturas_informadas(session: Session) -> list[PrevFatura]:
    return list(session.exec(select(PrevFatura).order_by(PrevFatura.mes)))


# ---- casa ---------------------------------------------------------------------------------------


def obter_casa(session: Session) -> ParametrosCasa:
    linha = session.get(PrevCasa, 1)
    return ParametrosCasa.de_dict(linha.dados if linha else None)


def salvar_casa(session: Session, casa: ParametrosCasa) -> None:
    linha = session.get(PrevCasa, 1) or PrevCasa(id=1)
    linha.dados = casa.como_dict()
    session.add(linha)
    session.commit()


# ---- cenários ----------------------------------------------------------------------------------


def criar_cenario(session: Session, nome: str) -> Cenario:
    nome = (nome or "").strip()
    if not nome:
        raise PlanejamentoInvalido("Dê um nome ao cenário.")
    if session.exec(select(Cenario).where(Cenario.nome == nome)).first():
        raise PlanejamentoInvalido(f"Já existe um cenário chamado '{nome}'.")
    c = Cenario(nome=nome)
    session.add(c)
    session.commit()
    session.refresh(c)
    return c


def definir_cenario_ativo(session: Session, cenario_id: int, ativo: bool) -> None:
    c = session.get(Cenario, cenario_id)
    if c is None:
        raise PlanejamentoInvalido(f"Cenário {cenario_id} não existe.")
    c.ativo = ativo
    session.add(c)
    session.commit()


def excluir_cenario(session: Session, cenario_id: int) -> None:
    for it in session.exec(select(CenarioItem).where(CenarioItem.cenario_id == cenario_id)):
        session.delete(it)
    session.flush()
    c = session.get(Cenario, cenario_id)
    if c is not None:
        session.delete(c)
    session.commit()


def adicionar_item(
    session: Session, cenario_id: int, descricao: str, valor, mes: date,
    tipo: str = "gasto", pagamento: str = "conta", parcelas: int = 1,
) -> CenarioItem:
    if session.get(Cenario, cenario_id) is None:
        raise PlanejamentoInvalido(f"Cenário {cenario_id} não existe.")
    if not (descricao or "").strip():
        raise PlanejamentoInvalido("Descreva o item.")
    if tipo not in ("gasto", "receita"):
        raise PlanejamentoInvalido(f"Tipo inválido: {tipo!r}.")
    if pagamento not in ("conta", "cartao"):
        raise PlanejamentoInvalido(f"Forma de pagamento inválida: {pagamento!r}.")
    v = _dec(valor)
    if v <= 0:
        raise PlanejamentoInvalido("O valor deve ser maior que zero.")
    parcelas = int(parcelas)
    if not 1 <= parcelas <= 60:
        raise PlanejamentoInvalido("O número de parcelas deve ficar entre 1 e 60.")
    if tipo == "receita":
        pagamento, parcelas = "conta", 1
    if pagamento == "conta":
        parcelas = 1
    it = CenarioItem(
        cenario_id=cenario_id, descricao=descricao.strip(), tipo=tipo, valor=v,
        mes=primeiro_dia(mes), pagamento=pagamento, parcelas=parcelas,
    )
    session.add(it)
    session.commit()
    session.refresh(it)
    return it


def remover_item(session: Session, item_id: int) -> None:
    it = session.get(CenarioItem, item_id)
    if it is not None:
        session.delete(it)
        session.commit()


def duplicar_cenario(session: Session, cenario_id: int, novo_nome: str, deslocar_meses: int = 0) -> Cenario:
    """Copia o cenário (e seus itens), opcionalmente deslocando todos os meses (ex.: +12)."""
    from core.previsao import somar_meses

    novo = criar_cenario(session, novo_nome)
    for it in session.exec(select(CenarioItem).where(CenarioItem.cenario_id == cenario_id)):
        session.add(CenarioItem(
            cenario_id=novo.id, descricao=it.descricao, tipo=it.tipo, valor=it.valor,
            mes=somar_meses(it.mes, deslocar_meses), pagamento=it.pagamento, parcelas=it.parcelas,
        ))
    session.commit()
    return novo


def listar_cenarios(session: Session) -> list[tuple[Cenario, list[CenarioItem]]]:
    itens = list(session.exec(select(CenarioItem).order_by(CenarioItem.mes, CenarioItem.id)))
    return [
        (c, [i for i in itens if i.cenario_id == c.id])
        for c in session.exec(select(Cenario).order_by(Cenario.nome))
    ]


# ---- lançamentos pontuais ----------------------------------------------------------------------


def marcar_pontuais(session: Session, origem: str, ids: list[int], pontual: bool = True) -> int:
    if origem not in ("conta", "cartao"):
        raise PlanejamentoInvalido(f"Origem inválida: {origem!r}.")
    existentes = {
        p.lancamento_id: p for p in session.exec(
            select(PrevPontual).where(PrevPontual.origem == origem, PrevPontual.lancamento_id.in_(ids))
        )
    } if ids else {}
    n = 0
    for i in ids:
        if pontual and i not in existentes:
            session.add(PrevPontual(origem=origem, lancamento_id=i))
            n += 1
        elif not pontual and i in existentes:
            session.delete(existentes[i])
            n += 1
    session.commit()
    return n


def ids_pontuais(session: Session, origem: str) -> set[int]:
    return {p.lancamento_id for p in session.exec(select(PrevPontual).where(PrevPontual.origem == origem))}


# ---- carga dos dados da previsão ---------------------------------------------------------------


def _expandir_premissas(
    premissas: list[PrevPremissa], origem: str, cats: dict[int, tuple[str, int | None]]
) -> list[Premissa]:
    """Cada categoria vale pelo papel da premissa mais próxima (ela mesma, o pai, o avô...)."""
    config = {p.categoria_id: p for p in premissas if p.origem == origem and p.categoria_id in cats}
    grupos: dict[int, set[int]] = {i: set() for i in config}
    for cid in cats:
        atual, vistos = cid, set()
        while atual is not None and atual not in vistos:
            if atual in config:
                grupos[atual].add(cid)
                break
            vistos.add(atual)
            atual = cats[atual][1]
    return [
        Premissa(origem, cats[i][0], frozenset(ids), config[i].papel,
                 None if config[i].valor_override is None else float(config[i].valor_override))
        for i, ids in grupos.items()
    ]


def carregar_dados(
    session: Session, hoje: date | None = None, todos_cenarios: bool = False
) -> tuple[DadosPrevisao, Parametros]:
    """Monta os dados da previsão a partir do banco. Levanta SemExtrato se não houver extrato.

    `todos_cenarios=True` traz também os cenários desligados (a tela escolhe quais usar)."""
    hoje = hoje or date.today()
    par = obter_parametros(session)
    contas = extratos_por_conta(session)
    if not contas:
        raise SemExtrato("Importe um extrato da conta: ele fornece o saldo de partida da previsão.")
    recentes = [mais_recente(g) for g in contas.values()]
    ultimo = mais_recente(recentes)
    saldo_contas = sum(float(e.saldo_final) for e in recentes)
    mes_ultimo = primeiro_dia(ultimo.periodo_fim)
    parcial = mes_ultimo >= primeiro_dia(hoje)  # o mês do extrato ainda não terminou

    lanc = list(session.exec(select(LancamentoConta)))
    if parcial:
        primeiro_mes = mes_ultimo
        # saldo no fim do mês anterior = saldo do extrato − o que já se movimentou no mês em andamento
        saldo_inicial = saldo_contas - sum(float(l.valor) for l in lanc if primeiro_dia(l.data) == mes_ultimo)
    else:
        primeiro_mes = date(mes_ultimo.year + mes_ultimo.month // 12, mes_ultimo.month % 12 + 1, 1)
        saldo_inicial = saldo_contas

    pontuais_c = ids_pontuais(session, "conta")
    meses_conta = sorted({primeiro_dia(l.data) for l in lanc if primeiro_dia(l.data) < primeiro_mes})
    hist_conta = pd.DataFrame(
        [
            {"mes": primeiro_dia(l.data), "categoria_id": l.categoria_id, "valor": -float(l.valor)}
            for l in lanc
            # inclui o mês em andamento (usado só nos valores recorrentes; as médias olham meses completos)
            if l.tipo == "saida" and primeiro_dia(l.data) <= primeiro_mes and l.id not in pontuais_c
        ],
        columns=["mes", "categoria_id", "valor"],
    )

    importacoes = list(session.exec(select(Importacao).order_by(Importacao.mes_referencia)))
    pontuais_k = ids_pontuais(session, "cartao")
    compras = [t for t in session.exec(select(Transacao).where(Transacao.tipo == "compra"))]
    hist_cartao = pd.DataFrame(
        [
            {"mes": t.mes_fatura, "categoria_id": t.categoria_id, "valor": float(t.valor),
             "parcela_atual": t.parcela_atual, "parcela_total": t.parcela_total}
            for t in compras if t.id not in pontuais_k
        ],
        columns=["mes", "categoria_id", "valor", "parcela_atual", "parcela_total"],
    )
    ultimo_mes_fatura = importacoes[-1].mes_referencia if importacoes else None
    parcelas_base = pd.DataFrame(
        [
            {"mes_fatura": t.mes_fatura, "valor": float(t.valor),
             "parcela_atual": t.parcela_atual, "parcela_total": t.parcela_total}
            for t in compras
            if t.mes_fatura == ultimo_mes_fatura and t.parcela_total and t.parcela_atual < t.parcela_total
        ],
        columns=["mes_fatura", "valor", "parcela_atual", "parcela_total"],
    )

    cats_conta = {c.id: (c.nome, c.pai_id) for c in session.exec(select(CategoriaConta))}
    cats_cartao = {c.id: (c.nome, c.pai_id) for c in session.exec(select(Categoria))}
    prem = listar_premissas(session)
    premissas = _expandir_premissas(prem, "conta", cats_conta) + _expandir_premissas(prem, "cartao", cats_cartao)

    cenarios = [
        ItemCenario(c.nome, i.descricao, i.tipo, float(i.valor), i.mes, i.pagamento, i.parcelas)
        for c, itens in listar_cenarios(session) if (c.ativo or todos_cenarios) for i in itens
    ]
    poup, res = saldos_atuais(session)
    dados = DadosPrevisao(
        primeiro_mes=primeiro_mes,
        saldo_inicial=round(saldo_inicial, 2),
        hist_conta=hist_conta,
        meses_conta=meses_conta,
        hist_cartao=hist_cartao,
        meses_cartao=[i.mes_referencia for i in importacoes],
        parcelas_base=parcelas_base,
        faturas_conhecidas={i.mes_referencia: float(i.valor_total) for i in importacoes},
        faturas_informadas={f.mes: float(f.valor) for f in listar_faturas_informadas(session)},
        receitas=[
            Receita(r.nome, float(r.valor), r.mes_inicio, r.mes_fim, r.eventual)
            for r in listar_receitas(session) if r.ativa
        ],
        premissas=premissas,
        cenarios=cenarios,
        poupanca_atual=poup,
        reserva_atual=res,
        aportes={a.mes: (None if a.poupanca is None else float(a.poupanca), None if a.reserva is None else float(a.reserva))
                 for a in listar_aportes(session)},
    )
    return dados, par


# ---- diagnóstico da cobertura das premissas ------------------------------------------------------


@dataclass(frozen=True)
class Cobertura:
    meses: int  # meses na janela
    total: float  # gasto na janela
    coberto: float  # em categorias recorrentes ou de média
    ignorado: float  # em categorias marcadas como ignorar ou sem papel
    sem_categoria: float


def cobertura(d: DadosPrevisao, par: Parametros, origem: str) -> Cobertura:
    """Quanto do gasto da janela está nas categorias que entram na previsão."""
    if origem == "conta":
        hist, base = d.hist_conta, d.meses_conta
    else:
        hist = d.hist_cartao
        hist = hist[hist["parcela_total"].isna()] if not hist.empty else hist  # à vista
        base = d.meses_cartao
    meses = janela(base, par.janela_meses)
    h = hist[hist["mes"].isin(meses)] if not hist.empty else hist
    total = float(h["valor"].sum()) if not h.empty else 0.0
    sem = float(h[h["categoria_id"].isna()]["valor"].sum()) if not h.empty else 0.0
    ids = set().union(*[p.categoria_ids for p in d.premissas if p.origem == origem and p.papel != "ignorar"]) \
        if any(p.origem == origem and p.papel != "ignorar" for p in d.premissas) else set()
    coberto = float(h[h["categoria_id"].isin(ids)]["valor"].sum()) if not h.empty else 0.0
    return Cobertura(len(meses), round(total, 2), round(coberto, 2), round(total - coberto - sem, 2), round(sem, 2))

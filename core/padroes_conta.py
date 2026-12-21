"""Categorias e regras iniciais sugeridas para a conta, a partir dos padrões dos extratos (Itaú, Bradesco e BB).

Não é aplicado sozinho: a página de Regras oferece um botão. É idempotente (rodar de novo não
duplica) e tudo pode ser editado depois. `aplicar_regras` classifica o que já está importado.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel import Session, select

from core.categorias import criar_categoria
from core.escopo import CONTA
from core import titulares
from core.regras import aplicar_regras, criar_regra

def _salario() -> list[tuple[str, float | None]]:
    """Todo Pix recebido do titular ou do cônjuge (nomes em `core.titulares`) é salário."""
    return [
        *[(f"pix transf {n}", 0.01) for n in titulares.primeiros()],
        ("transf saldo c/sal", 0.01),
        *[(f"pix - recebido {n}", 0.01) for n in titulares.completos()],
    ]


# categoria → [(padrão, valor_min)]; valor_min=0.01 limita a entradas (só dinheiro que entrou).
def padroes() -> dict[str, list[tuple[str, float | None]]]:
    return {"Salário": _salario(), **_FIXOS}


_FIXOS: dict[str, list[tuple[str, float | None]]] = {
    "Rendimentos": [("rend pago", None), ("rentab.invest", None)],
    "Moradia": [("pag boleto thais imobiliaria", None)],
    "Telefonia": [("da claro", None)],
    "Previdência": [("premio vgbl", None)],
    "Tarifas e impostos": [("iof", None), ("pacote de servicos", None), ("tarifa msg", None)],
    "Alimentação": [("paes e d", None), ("dog do jp", None), ("sra brigadei", None)],
    "Lazer": [("cine park", None), ("buracodojazz", None), ("ingresso.co", None)],
    "Transporte": [("estac", None)],
}


@dataclass(frozen=True)
class ResultadoPadroes:
    categorias_criadas: int
    regras_criadas: int
    classificados: int


def criar_padroes_iniciais(session: Session) -> ResultadoPadroes:
    existentes = {c.nome.lower(): c for c in session.exec(select(CONTA.Categoria))}
    regras = {(r.padrao.lower(), r.categoria_id) for r in session.exec(select(CONTA.Regra))}
    cats_novas = regras_novas = 0
    for nome, itens in padroes().items():
        cat = existentes.get(nome.lower())
        if cat is None:
            cat = criar_categoria(session, nome, escopo=CONTA)
            existentes[nome.lower()] = cat
            cats_novas += 1
        for padrao, vmin in itens:
            if (padrao, cat.id) in regras:
                continue
            criar_regra(session, padrao, cat.id, "contem", prioridade=100, valor_min=vmin, escopo=CONTA)
            regras.add((padrao, cat.id))
            regras_novas += 1
    r = aplicar_regras(session, escopo=CONTA)
    return ResultadoPadroes(cats_novas, regras_novas, r.classificadas)

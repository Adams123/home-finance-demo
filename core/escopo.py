"""Escopo = qual "lado" do app uma operação atua: cartão (faturas) ou conta (extrato).

Categorias, regras e lançamentos têm as mesmas operações nos dois lados (criar categoria, aplicar
regras, sugerir...), só mudam as tabelas. Em vez de duplicar o código, as funções de
`categorias`, `regras`, `sugestoes` e `busca` recebem um `Escopo` (padrão: cartão)."""

from __future__ import annotations

from dataclasses import dataclass

from core.models import Categoria, CategoriaConta, LancamentoConta, Regra, RegraConta, Transacao


@dataclass(frozen=True)
class Escopo:
    nome: str
    Categoria: type
    Regra: type
    Item: type  # o lançamento: Transacao (cartão) ou LancamentoConta (conta)
    campo_data: str
    # Tipos que não são gasto/receita e por isso não são classificados nem sugeridos.
    tipos_fora: tuple[str, ...]

    @property
    def data(self):
        """Coluna da data do lançamento (data_compra no cartão, data na conta)."""
        return getattr(self.Item, self.campo_data)

    def classificavel(self):
        """Condição SQL: o lançamento participa da classificação."""
        return self.Item.tipo.not_in(self.tipos_fora)


CARTAO = Escopo("cartao", Categoria, Regra, Transacao, "data_compra", ("pagamento",))
CONTA = Escopo("conta", CategoriaConta, RegraConta, LancamentoConta, "data", ("pagamento_fatura", "transferencia"))

_POR_NOME = {e.nome: e for e in (CARTAO, CONTA)}


def por_nome(nome: str) -> Escopo:
    return _POR_NOME[nome]

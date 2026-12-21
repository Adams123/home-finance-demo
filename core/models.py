"""Modelos SQLModel. Categorias e regras existem aqui apenas como tabelas (módulos 2 e 3)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import JSON, Column, Numeric, UniqueConstraint
from sqlmodel import Field, SQLModel


# O Streamlit recarrega os módulos do projeto quando os arquivos mudam (ex.: após um push),
# mas o metadata global do SQLModel sobrevive. Sem isso, a segunda execução deste módulo
# falha com "Table ... is already defined for this MetaData instance".
_REDEFINIVEL = {"extend_existing": True}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


class Categoria(SQLModel, table=True):
    __tablename__ = "categorias"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    nome: str = Field(index=True, unique=True)
    cor: str | None = None
    ativa: bool = True
    pai_id: int | None = Field(default=None, foreign_key="categorias.id")


class Regra(SQLModel, table=True):
    __tablename__ = "regras"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    padrao: str
    tipo_match: str = "contem"  # contem | comeca_com | regex
    categoria_id: int = Field(foreign_key="categorias.id")
    prioridade: int = 100
    ativa: bool = True
    # Condição opcional de valor, somada ao padrão de texto. Limites inclusivos;
    # valor exato = mesmo número nos dois. None = sem limite daquele lado.
    valor_min: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))
    valor_max: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))


class Importacao(SQLModel, table=True):
    __tablename__ = "importacoes"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    arquivo: str
    hash_arquivo: str = Field(index=True, unique=True)
    final_cartao: str | None = None
    mes_referencia: date
    vencimento: date | None = None
    valor_total: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))
    importado_em: datetime = Field(default_factory=_agora)


class Transacao(SQLModel, table=True):
    __tablename__ = "transacoes"
    __table_args__ = (
        UniqueConstraint("hash_dedup", name="uq_transacoes_hash_dedup"),
        _REDEFINIVEL,
    )

    id: int | None = Field(default=None, primary_key=True)
    importacao_id: int = Field(foreign_key="importacoes.id", index=True)
    mes_fatura: date = Field(index=True)  # dia 1 do mês da fatura
    data_compra: date
    descricao_original: str
    descricao_normalizada: str
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))
    parcela_atual: int | None = None
    parcela_total: int | None = None
    tipo: str  # compra | pagamento | estorno
    titularidade: str | None = None
    nome: str | None = None
    tipo_cartao: str | None = None
    final_cartao: str | None = None
    categoria_id: int | None = Field(default=None, foreign_key="categorias.id")
    origem_categoria: str | None = None  # "manual" | "regra:<id>"
    hash_dedup: str


# ---- Gerenciamento de Conta (extrato da conta corrente) ----------------------------------------
# Categorias e regras da conta são tabelas próprias: o vocabulário é outro (salário, aluguel...)
# e as do cartão não devem ser poluídas.


class CategoriaConta(SQLModel, table=True):
    __tablename__ = "categorias_conta"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    nome: str = Field(index=True, unique=True)
    cor: str | None = None
    ativa: bool = True
    pai_id: int | None = Field(default=None, foreign_key="categorias_conta.id")


class RegraConta(SQLModel, table=True):
    __tablename__ = "regras_conta"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    padrao: str
    tipo_match: str = "contem"  # contem | comeca_com | regex
    categoria_id: int = Field(foreign_key="categorias_conta.id")
    prioridade: int = 100
    ativa: bool = True
    valor_min: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))
    valor_max: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))


class Extrato(SQLModel, table=True):
    __tablename__ = "extratos"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    arquivo: str
    hash_arquivo: str = Field(index=True, unique=True)
    banco: str = Field(default="itau", sa_column_kwargs={"server_default": "itau"})  # itau | bradesco | bb
    agencia: str | None = None
    conta: str | None = None
    periodo_inicio: date
    periodo_fim: date
    saldo_inicial: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))
    saldo_final: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))
    importado_em: datetime = Field(default_factory=_agora)


class LancamentoConta(SQLModel, table=True):
    __tablename__ = "lancamentos_conta"
    __table_args__ = (
        UniqueConstraint("hash_dedup", name="uq_lancamentos_conta_hash_dedup"),
        _REDEFINIVEL,
    )

    id: int | None = Field(default=None, primary_key=True)
    extrato_id: int = Field(foreign_key="extratos.id", index=True)
    data: date = Field(index=True)
    descricao_original: str
    descricao_normalizada: str
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))  # + entrada, - saída
    # entrada | saida | rendimento | transferencia | pagamento_fatura
    # (os dois últimos não são receita nem despesa: ficam fora das somas do dashboard)
    tipo: str
    conta: str | None = None
    categoria_id: int | None = Field(default=None, foreign_key="categorias_conta.id")
    origem_categoria: str | None = None  # "manual" | "regra:<id>" | "transferencia"
    hash_dedup: str


class FuturoConta(SQLModel, table=True):
    """Agendamentos da seção "lançamentos futuros" do extrato (ainda não realizados).

    Cada importação grava os do seu arquivo; o dashboard mostra os do extrato mais recente."""

    __tablename__ = "futuros_conta"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    extrato_id: int = Field(foreign_key="extratos.id", index=True)
    data: date
    descricao_original: str
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))


# ---- Planejamento (previsão de balanço futuro) -------------------------------------------------
# Tudo aqui é configuração digitada pelo usuário; os números do histórico vêm das tabelas acima.


class PrevReceita(SQLModel, table=True):
    """Receita esperada. Fixa: vale todo mês da vigência (ex.: salário base). Eventual: um mês só
    (ex.: 1/3 de férias, plantão)."""

    __tablename__ = "prev_receitas"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    nome: str
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))
    mes_inicio: date  # dia 1
    mes_fim: date | None = None  # dia 1; None = sem fim (ignorado nas eventuais)
    eventual: bool = False
    ativa: bool = True


class PrevPremissa(SQLModel, table=True):
    """Papel de uma categoria na previsão: recorrente | media | ignorar.

    `categoria_id` aponta para `categorias` (origem 'cartao') ou `categorias_conta` (origem 'conta');
    por serem duas tabelas não há chave estrangeira."""

    __tablename__ = "prev_premissas"
    __table_args__ = (UniqueConstraint("origem", "categoria_id", name="uq_prev_premissa"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    origem: str  # conta | cartao
    categoria_id: int
    papel: str
    valor_override: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))


class PrevParametros(SQLModel, table=True):
    """Parâmetros gerais da previsão (uma única linha, id=1)."""

    __tablename__ = "prev_parametros"
    __table_args__ = _REDEFINIVEL

    id: int = Field(default=1, primary_key=True)
    horizonte: int = 12
    janela_meses: int | None = None  # None = toda a base
    metodo: str = "media"  # media | mediana
    incluir_novos_parcelamentos: bool = False
    descontar_aportes: bool = True
    reserva_minima: Decimal = Field(default=Decimal("0"), sa_column=Column(Numeric(12, 2), nullable=False, default=0))
    aporte_poupanca: Decimal = Field(default=Decimal("0"), sa_column=Column(Numeric(12, 2), nullable=False, default=0))
    aporte_reserva: Decimal = Field(default=Decimal("0"), sa_column=Column(Numeric(12, 2), nullable=False, default=0))
    rendimento_poupanca: Decimal = Field(default=Decimal("0"), sa_column=Column(Numeric(7, 4), nullable=False, default=0))  # % ao mês
    rendimento_reserva: Decimal = Field(default=Decimal("0"), sa_column=Column(Numeric(7, 4), nullable=False, default=0))  # % ao mês


class PrevSaldoPoupanca(SQLModel, table=True):
    """Saldo informado por você, por mês: poupança e reserva de emergência (um registro por mês)."""

    __tablename__ = "prev_saldos_poupanca"
    __table_args__ = (UniqueConstraint("mes", name="uq_prev_saldo_mes"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    mes: date  # dia 1
    poupanca: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))
    reserva: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))


class PrevAporte(SQLModel, table=True):
    """Aporte planejado de um mês específico, no lugar do aporte padrão dos parâmetros."""

    __tablename__ = "prev_aportes"
    __table_args__ = (UniqueConstraint("mes", name="uq_prev_aporte_mes"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    mes: date  # dia 1
    poupanca: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))
    reserva: Decimal | None = Field(default=None, sa_column=Column(Numeric(12, 2), nullable=True))


class Cenario(SQLModel, table=True):
    __tablename__ = "cenarios"
    __table_args__ = (UniqueConstraint("nome", name="uq_cenario_nome"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    nome: str
    ativo: bool = True


class CenarioItem(SQLModel, table=True):
    __tablename__ = "cenario_itens"
    __table_args__ = _REDEFINIVEL

    id: int | None = Field(default=None, primary_key=True)
    cenario_id: int = Field(foreign_key="cenarios.id", index=True)
    descricao: str
    tipo: str = "gasto"  # gasto | receita
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))  # total, positivo
    mes: date  # dia 1: mês do gasto à vista, ou da 1ª parcela na fatura do cartão
    pagamento: str = "conta"  # conta | cartao
    parcelas: int = 1


class PrevFatura(SQLModel, table=True):
    """Total informado de uma fatura ainda não fechada. Vale na previsão até a fatura ser importada."""

    __tablename__ = "prev_faturas"
    __table_args__ = (UniqueConstraint("mes", name="uq_prev_fatura_mes"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    mes: date  # dia 1: mês da fatura (vencimento)
    valor: Decimal = Field(sa_column=Column(Numeric(12, 2), nullable=False))


class PrevCasa(SQLModel, table=True):
    """Dados do planejamento da casa (uma única linha, id=1). Campos em `core.casa.ParametrosCasa`."""

    __tablename__ = "prev_casa"
    __table_args__ = _REDEFINIVEL

    id: int = Field(default=1, primary_key=True)
    dados: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))


class PrevPontual(SQLModel, table=True):
    """Lançamento marcado como pontual: fica fora das médias e dos valores recorrentes."""

    __tablename__ = "prev_pontuais"
    __table_args__ = (UniqueConstraint("origem", "lancamento_id", name="uq_prev_pontual"), _REDEFINIVEL)

    id: int | None = Field(default=None, primary_key=True)
    origem: str  # conta | cartao
    lancamento_id: int

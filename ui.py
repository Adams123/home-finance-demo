"""Cola entre Streamlit e o core: engine, sessão e leituras em cache. Só a UI importa Streamlit.

Por que cache: no Streamlit cada clique em um widget roda a página inteira de novo. Sem cache,
cada clique refazia as consultas ao banco (uma ida e volta de rede cada) e as contas pesadas.
Aqui as leituras ficam em `st.cache_data` e são descartadas em dois casos:
- qualquer `commit` de uma sessão criada por `sessao()` (importar, classificar, criar regra...);
- passados `TTL` segundos, para pegar mudanças feitas por fora (outro dispositivo, scripts).
"""

import os
from dataclasses import dataclass
from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import event
from sqlmodel import Session

from core.busca import buscar_transacoes
from core.categorias import listar_categorias
from core.conciliacao import Conciliacao, conciliar
from core.consultas import carregar_df
from core.consultas_conta import Agendado, carregar_df_conta, proximos_agendamentos, saldo_diario, ultimo_dia_coberto
from core.escopo import por_nome
from core.db import get_engine
from core.folga import Deposito, SaldoConta, depositos_do_mes, dias_usuais, saldos_das_contas
from core.importacao import FaturaImportada, listar_importacoes
from core.importacao_conta import ExtratoImportado, listar_extratos
from core.regras import descrever_origem, listar_regras, previsualizar
from core.planejamento import (
    SemExtrato, carregar_dados, ids_pontuais, listar_aportes, listar_cenarios, listar_premissas,
    listar_receitas, listar_saldos,
)
from core.previsao import DadosPrevisao, Parametros
from core.sugestoes import LIMIAR_PADRAO, ItemDoGrupo, SemSugestao, Sugestao, detalhar, sem_sugestao, sugerir_categorias

TTL = 120  # segundos


def _url_dos_secrets() -> str | None:
    """DATABASE_URL de st.secrets. Sem secrets.toml (dev local) devolve None; secrets
    inválidos ou com outro nome de chave geram um erro que explica o que corrigir."""
    try:
        url = st.secrets.get("DATABASE_URL")
        chaves = list(st.secrets.keys())
    except FileNotFoundError:  # sem secrets.toml: o app usa o ambiente / .env.local
        return None
    except Exception as e:
        raise RuntimeError(
            "Os secrets do Streamlit não puderam ser lidos (formato TOML inválido?). "
            "Em App settings > Secrets, use exatamente: DATABASE_URL = \"postgresql://...\" "
            f"(com aspas retas). Detalhe: {type(e).__name__}"
        ) from e
    if not url and chaves:
        raise RuntimeError(
            f"Os secrets não têm a chave DATABASE_URL (chaves encontradas: {', '.join(chaves)}). "
            "Confira o nome, com letras maiúsculas e sem espaços."
        )
    return url


def modo_demo() -> bool:
    """Demonstração com dados fictícios: variável `DEMO` (ou o mesmo nome em st.secrets) ligada.

    Nesse modo o app NUNCA lê DATABASE_URL: usa um banco temporário próprio, preenchido pelo gerador."""
    ligados = ("1", "true", "sim", "yes", "on")
    if os.environ.get("DEMO", "").strip().lower() in ligados:
        return True
    try:
        return str(st.secrets.get("DEMO", "")).strip().lower() in ligados
    except Exception:  # sem secrets.toml (dev local)
        return False


def _engine_demo():
    import tempfile
    from pathlib import Path

    from sqlalchemy import create_engine

    from core.db import criar_tabelas
    from core.demo import popular

    arquivo = Path(tempfile.mkdtemp(prefix="home-finance-demo-")) / "demo.db"
    eng = create_engine(f"sqlite:///{arquivo}", connect_args={"check_same_thread": False, "timeout": 30})
    criar_tabelas(eng)
    with Session(eng) as s:
        popular(s)
    return eng


@st.cache_resource(show_spinner="Gerando os dados do demo...")
def engine():
    if modo_demo():
        return _engine_demo()
    url = _url_dos_secrets() or os.environ.get("DATABASE_URL")
    if not url and not os.path.exists(".env.local"):
        raise RuntimeError(
            "Nenhum secret DATABASE_URL foi encontrado. No Streamlit Cloud: Manage app > Settings > "
            "Secrets, cole DATABASE_URL = \"postgresql://...\", clique em Save e depois em Reboot app."
        )
    return get_engine(url)


def invalidar_cache() -> None:
    """Descarta todas as leituras em cache (próxima leitura vai ao banco)."""
    st.cache_data.clear()


def restaurar_demo() -> None:
    """Descarta o banco do demo (e o que os visitantes alteraram): o próximo acesso gera tudo de novo."""
    st.cache_resource.clear()
    st.cache_data.clear()


def sessao() -> Session:
    """Sessão do banco. Todo commit feito por ela invalida o cache, então escritas nunca deixam
    uma tela mostrando dado velho. Sessões só de leitura não fazem commit e não invalidam nada."""
    s = Session(engine())
    event.listen(s, "after_commit", lambda _sessao: invalidar_cache())
    return s


def brl(valor) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def brl_md(valor) -> str:
    """`brl` para textos em Markdown (caption, aviso, rótulo): dois "$" no texto viram fórmula."""
    return brl(valor).replace("$", "\\$")


# Streamlit não tem essa opção: um script na página seleciona o conteúdo da caixa numérica ao clicar,
# e o que for digitado substitui o valor. `window.__selecionar` evita registrar de novo a cada rerun.
_SELECIONAR = """<script>
if (!window.__selecionar) {
  window.__selecionar = true;
  const numerica = (e) => e.target.matches && e.target.matches('[data-testid="stNumberInput"] input');
  let recem = null;
  document.addEventListener("focusin", (e) => {
    if (!numerica(e)) return;
    recem = e.target;
    setTimeout(() => e.target.select(), 0);
  });
  // o soltar do primeiro clique desfaria a seleção
  document.addEventListener("mouseup", (e) => {
    if (e.target === recem) { e.preventDefault(); recem = null; }
  }, true);
}
</script>"""


def selecionar_ao_clicar() -> None:
    st.html(_SELECIONAR, unsafe_allow_javascript=True)


# ---- leituras em cache ---------------------------------------------------------------------------
# Retornam dados simples (DataFrames, dataclasses), nunca objetos do SQLAlchemy.


@dataclass(frozen=True)
class CategoriaVista:
    id: int
    nome: str
    ativa: bool
    pai_id: int | None


@st.cache_data(ttl=TTL, show_spinner=False)
def categorias_vistas(escopo: str = "cartao") -> tuple[CategoriaVista, ...]:
    """Todas as categorias do escopo ("cartao" ou "conta"), em ordem alfabética."""
    with sessao() as s:
        return tuple(
            CategoriaVista(c.id, c.nome, c.ativa, c.pai_id) for c in listar_categorias(s, escopo=por_nome(escopo))
        )


def categorias_ativas(escopo: str = "cartao") -> list[CategoriaVista]:
    return [c for c in categorias_vistas(escopo) if c.ativa]


@st.cache_data(ttl=TTL, show_spinner=False)
def lancamentos_df() -> pd.DataFrame:
    """Todos os lançamentos (menos pagamentos da fatura anterior), com a categoria resolvida."""
    with sessao() as s:
        return carregar_df(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def busca(termo: str, so_sem_categoria: bool, escopo: str = "cartao") -> tuple[list[dict], int]:
    """Resultado da busca livre: (linhas para exibir, total encontrado)."""
    esc = por_nome(escopo)
    with sessao() as s:
        achadas, total = buscar_transacoes(s, termo, apenas_sem_categoria=so_sem_categoria, escopo=esc)
        linhas = [
            {
                "id": t.id,
                "data": getattr(t, esc.campo_data),
                "descricao": t.descricao_original,
                "valor": float(t.valor),
                "parcela": f"{t.parcela_atual}/{t.parcela_total}" if getattr(t, "parcela_total", None) else "",
                "categoria_id": t.categoria_id,
            }
            for t in achadas
        ]
    return linhas, total


@st.cache_data(ttl=TTL, show_spinner=False)
def sugestoes_calculadas(
    limiar: float = LIMIAR_PADRAO, escopo: str = "cartao"
) -> tuple[list[Sugestao], list[SemSugestao]]:
    """Sugestões de categoria e, em separado, os lançamentos sem sugestão (a conta é cara)."""
    with sessao() as s:
        sugestoes = sugerir_categorias(s, limiar=limiar, escopo=por_nome(escopo))
        return sugestoes, sem_sugestao(s, sugestoes, escopo=por_nome(escopo))


@st.cache_data(ttl=TTL, show_spinner=False)
def itens_do_grupo(ids: tuple[int, ...], escopo: str = "cartao") -> list[ItemDoGrupo]:
    with sessao() as s:
        return detalhar(s, ids, escopo=por_nome(escopo))


@dataclass(frozen=True)
class RegraVista:
    id: int
    padrao: str
    tipo_match: str
    categoria_id: int
    prioridade: int
    ativa: bool
    valor_min: object  # Decimal | None
    valor_max: object  # Decimal | None


@st.cache_data(ttl=TTL, show_spinner=False)
def regras_vistas(escopo: str = "cartao") -> tuple[RegraVista, ...]:
    """Regras na ordem de precedência (prioridade, depois id)."""
    with sessao() as s:
        return tuple(
            RegraVista(r.id, r.padrao, r.tipo_match, r.categoria_id, r.prioridade, r.ativa, r.valor_min, r.valor_max)
            for r in listar_regras(s, escopo=por_nome(escopo))
        )


@st.cache_data(ttl=TTL, show_spinner=False)
def previa_regra(
    padrao: str, tipo_match: str, valor_min, valor_max, limite: int = 20, escopo: str = "cartao"
) -> tuple[int, int, list[dict]]:
    """(quantos lançamentos a regra casaria, quantos deles já têm categoria, amostra).

    Levanta RegraInvalida (não fica em cache)."""
    esc = por_nome(escopo)
    with sessao() as s:
        n, casadas = previsualizar(
            s, padrao, tipo_match, limite=None, valor_min=valor_min, valor_max=valor_max, escopo=esc
        )
        regras = {r.id: r for r in listar_regras(s, escopo=esc)}
        nomes = {c.id: c.nome for c in listar_categorias(s, escopo=esc)}
        ja_classificadas = sum(t.categoria_id is not None for t in casadas)
        return n, ja_classificadas, [
            {"descricao": t.descricao_original, "valor": float(t.valor), "atual": descrever_origem(t, regras, nomes)}
            for t in casadas[:limite]
        ]


@st.cache_data(ttl=TTL, show_spinner=False)
def faturas_importadas() -> list[FaturaImportada]:
    """Faturas já importadas, da mais recente para a mais antiga."""
    with sessao() as s:
        return listar_importacoes(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def extratos_importados() -> list[ExtratoImportado]:
    """Extratos da conta já importados, do mais recente para o mais antigo."""
    with sessao() as s:
        return listar_extratos(s)


# ---- conta ---------------------------------------------------------------------------------------


@st.cache_data(ttl=TTL, show_spinner=False)
def lancamentos_conta_df() -> pd.DataFrame:
    """Todos os lançamentos da conta, com a categoria resolvida."""
    with sessao() as s:
        return carregar_df_conta(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def saldo_diario_conta() -> pd.DataFrame:
    with sessao() as s:
        return saldo_diario(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def ultimo_dia_do_extrato():
    with sessao() as s:
        return ultimo_dia_coberto(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def conciliacao_vista() -> Conciliacao:
    with sessao() as s:
        return conciliar(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def agendamentos_conta() -> list[Agendado]:
    with sessao() as s:
        return proximos_agendamentos(s)


# ---- planejamento --------------------------------------------------------------------------------
# Dados simples (dicts, DataFrames, dataclasses), nunca objetos do SQLAlchemy.


@st.cache_data(ttl=TTL, show_spinner=False)
def previsao_dados() -> tuple[DadosPrevisao, Parametros] | None:
    """Dados da previsão (com todos os cenários) ou None se ainda não há extrato."""
    with sessao() as s:
        try:
            return carregar_dados(s, todos_cenarios=True)
        except SemExtrato:
            return None


@st.cache_data(ttl=TTL, show_spinner=False)
def folga_base() -> tuple[list[SaldoConta], dict[int, int]]:
    """Saldo de cada conta e o dia usual de cada conta a pagar."""
    with sessao() as s:
        return saldos_das_contas(s), dias_usuais(s)


@st.cache_data(ttl=TTL, show_spinner=False)
def depositos_vistos(mes: date) -> dict[str, list[Deposito]]:
    with sessao() as s:
        return depositos_do_mes(s, mes)


@st.cache_data(ttl=TTL, show_spinner=False)
def receitas_vistas() -> list[dict]:
    with sessao() as s:
        return [
            {"id": r.id, "nome": r.nome, "valor": float(r.valor), "mes_inicio": r.mes_inicio,
             "mes_fim": r.mes_fim, "eventual": r.eventual, "ativa": r.ativa}
            for r in listar_receitas(s)
        ]


@st.cache_data(ttl=TTL, show_spinner=False)
def premissas_vistas() -> dict[tuple[str, int], dict]:
    """(origem, categoria_id) → {papel, valor_override}."""
    with sessao() as s:
        return {
            (p.origem, p.categoria_id): {"papel": p.papel, "valor_override": None if p.valor_override is None else float(p.valor_override)}
            for p in listar_premissas(s)
        }


@st.cache_data(ttl=TTL, show_spinner=False)
def saldos_vistos() -> list[dict]:
    with sessao() as s:
        return [
            {"mes": x.mes, "poupanca": None if x.poupanca is None else float(x.poupanca),
             "reserva": None if x.reserva is None else float(x.reserva)}
            for x in listar_saldos(s)
        ]


@st.cache_data(ttl=TTL, show_spinner=False)
def aportes_vistos() -> dict:
    with sessao() as s:
        return {
            a.mes: (None if a.poupanca is None else float(a.poupanca), None if a.reserva is None else float(a.reserva))
            for a in listar_aportes(s)
        }


@st.cache_data(ttl=TTL, show_spinner=False)
def cenarios_vistos() -> list[dict]:
    with sessao() as s:
        return [
            {"id": c.id, "nome": c.nome, "ativo": c.ativo,
             "itens": [{"id": i.id, "descricao": i.descricao, "tipo": i.tipo, "valor": float(i.valor),
                        "mes": i.mes, "pagamento": i.pagamento, "parcelas": i.parcelas} for i in itens]}
            for c, itens in listar_cenarios(s)
        ]


@st.cache_data(ttl=TTL, show_spinner=False)
def pontuais_vistos(origem: str) -> set[int]:
    with sessao() as s:
        return ids_pontuais(s, origem)

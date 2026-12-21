"""Home Finance — ponto de entrada. Define o menu lateral e a página de importação da fatura."""

import os

os.environ.setdefault("DEMO", "1")  # cópia pública: nunca banco real

import streamlit as st

from core.importacao import TotalNaoConfere, importar_fatura, meses_sem_fatura
from core.parser import FaturaInvalida
from core.demo import NOMES
from ui import brl, faturas_importadas, invalidar_cache, modo_demo, restaurar_demo, selecionar_ao_clicar, sessao


def importar():
    st.set_page_config(page_title="Importar Fatura", page_icon="💳", layout="centered")
    st.title("Importar fatura")
    st.caption("Envie o xlsx da fatura do Itaú. Reenviar o mesmo arquivo não duplica nada.")

    arquivo = st.file_uploader("Fatura (xlsx)", type="xlsx")
    if arquivo is not None and st.button("Importar", type="primary"):
        try:
            with sessao() as s:
                r = importar_fatura(s, arquivo.getvalue(), arquivo.name)
        except (FaturaInvalida, TotalNaoConfere) as e:
            st.error(str(e))
        else:
            if r.arquivo_ja_importado:
                st.info("Este arquivo já tinha sido importado. Nada foi alterado.")
            else:
                st.success(
                    f"Fatura {r.mes_referencia:%m/%Y}: {r.inseridas} lançamentos novos, "
                    f"{r.ignoradas_duplicadas} já existiam. "
                    f"{r.classificadas_por_regra} classificados por regra."
                )

    # Depois do botão: assim a fatura recém-importada já aparece na lista.
    st.subheader("Faturas importadas")
    importadas = faturas_importadas()
    if not importadas:
        st.caption("Nenhuma fatura importada ainda.")
        return
    meses = sorted({f.mes_referencia for f in importadas})
    st.caption(f"{len(meses)} meses: " + " · ".join(f"**{m:%m/%Y}**" for m in meses))
    faltam = meses_sem_fatura(meses)
    if faltam:
        st.warning("Sem fatura importada em: " + ", ".join(f"{m:%m/%Y}" for m in faltam))
    st.dataframe(
        [
            {
                "Fatura": f"{f.mes_referencia:%m/%Y}",
                "Vencimento": f.vencimento,
                "Valor da fatura": brl(f.valor_total),
                "Lançamentos": f.lancamentos,
                "Arquivo": f.arquivo,
                "Importada em": f.importado_em,
            }
            for f in importadas
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "Vencimento": st.column_config.DateColumn(format="DD/MM/YY"),
            "Importada em": st.column_config.DatetimeColumn(format="DD/MM/YY HH:mm", timezone="America/Sao_Paulo"),
        },
    )


# Com st.navigation o menu usa estes títulos (sem ele, a página principal apareceria como "app").
# Os dicionários viram seções no menu lateral. As URLs do cartão não mudaram; as da conta levam o
# prefixo "conta-" porque várias páginas têm o mesmo título nas duas seções.
DEMO = modo_demo()
if DEMO:
    os.environ["TITULARES"] = NOMES  # nomes fictícios do demo (ver core.titulares)


def _paginas(importar_fatura_, importar_extrato_):
    """No demo as páginas de importar somem: ninguém deve enviar fatura ou extrato reais a ele."""
    return {
        "Visão geral": [
            st.Page("pages/geral/consolidado.py", title="Gastos consolidados", icon="🧭", url_path="geral-gastos",
                    default=DEMO),
        ],
        "Gerenciamento de Cartão": [
            *([] if DEMO else [st.Page(importar_fatura_, title="Importar Fatura", icon="💳", url_path="importar",
                                       default=True)]),
            st.Page("pages/cartao/1_Categorias.py", title="Categorias", icon="🏷️"),
            st.Page("pages/cartao/2_Classificar.py", title="Classificar", icon="🧾"),
            st.Page("pages/cartao/3_Regras.py", title="Regras", icon="⚙️"),
            st.Page("pages/cartao/4_Dashboard.py", title="Dashboard", icon="📊"),
            st.Page("pages/cartao/5_Sugestoes.py", title="Sugestões", icon="💡"),
        ],
        "Gerenciamento de Conta": [
            *([] if DEMO else [st.Page(importar_extrato_, title="Importar Extrato", icon="🏦", url_path="conta-importar")]),
            st.Page("pages/conta/categorias.py", title="Categorias", icon="🏷️", url_path="conta-categorias"),
            st.Page("pages/conta/classificar.py", title="Classificar", icon="🧾", url_path="conta-classificar"),
            st.Page("pages/conta/regras.py", title="Regras", icon="⚙️", url_path="conta-regras"),
            st.Page("pages/conta/sugestoes.py", title="Sugestões", icon="💡", url_path="conta-sugestoes"),
            st.Page("pages/conta/dashboard.py", title="Dashboard", icon="📊", url_path="conta-dashboard"),
            st.Page("pages/conta/conciliacao.py", title="Conciliação", icon="🔗", url_path="conta-conciliacao"),
        ],
        "Planejamento": [
            st.Page("pages/planejamento/guardar.py", title="Quanto posso guardar", icon="🐷", url_path="plano-guardar"),
            st.Page("pages/planejamento/casa.py", title="Compra da casa", icon="🏠", url_path="plano-casa"),
            st.Page("pages/planejamento/balanco.py", title="Balanço futuro", icon="📈", url_path="plano-balanco"),
            st.Page("pages/planejamento/receitas.py", title="Receitas esperadas", icon="💰", url_path="plano-receitas"),
            st.Page("pages/planejamento/premissas.py", title="Premissas de gastos", icon="🧮", url_path="plano-premissas"),
            st.Page("pages/planejamento/poupanca.py", title="Poupança e reserva", icon="🏦", url_path="plano-poupanca"),
            st.Page("pages/planejamento/cenarios.py", title="Cenários", icon="🧳", url_path="plano-cenarios"),
        ],
    }


pagina = st.navigation(_paginas(importar, None if DEMO else "pages/conta/importar_extrato.py"))
if DEMO:
    st.info("🎭 **Demonstração com dados fictícios.** Pessoas, bancos e valores são inventados. "
            "Você pode mexer à vontade: os dados voltam ao original quando o app reinicia.")
with st.sidebar:
    st.divider()
    if DEMO:
        if st.button("↺ Restaurar dados do demo", help="Descarta as suas alterações e gera os dados de novo."):
            restaurar_demo()
            st.rerun()
    elif st.button("↻ Atualizar dados", help="Releia do banco. Útil se você alterou dados por outro dispositivo."):
        invalidar_cache()
        st.rerun()

selecionar_ao_clicar()
pagina.run()

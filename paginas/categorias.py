"""Gestão de categorias: criar, renomear, mesclar, desativar."""

import streamlit as st

from core.categorias import (
    CategoriaInvalida,
    criar_categoria,
    definir_ativa,
    definir_pai,
    mesclar_categorias,
    renomear_categoria,
)
from ui import categorias_vistas, sessao

from core.escopo import por_nome as escopo_por_nome


def render(escopo: str = "cartao"):
    ESC = escopo_por_nome(escopo)

    st.set_page_config(page_title="Categorias", page_icon="🏷️", layout="centered")
    st.title("Categorias")


    def executar(acao, ok: str):
        """Roda uma ação do core e mostra o erro de regra de negócio, se houver."""
        try:
            acao()
        except CategoriaInvalida as e:
            st.error(str(e))
        else:
            st.toast(ok)
            st.rerun()


    with sessao() as s:
        categorias = list(categorias_vistas(escopo))  # em cache; escritas abaixo o invalidam
        por_id = {c.id: c for c in categorias}
        nomes = {c.id: c.nome + ("" if c.ativa else " (desativada)") for c in categorias}

        with st.form("nova", clear_on_submit=True):
            st.subheader("Nova categoria")
            nome = st.text_input("Nome")
            pai = st.selectbox(
                "Categoria pai (opcional)",
                [None] + [c.id for c in categorias if c.ativa],
                format_func=lambda i: "—" if i is None else nomes[i],
            )
            if st.form_submit_button("Criar", type="primary"):
                executar(lambda: criar_categoria(s, nome, pai_id=pai, escopo=ESC), "Categoria criada")

        if not categorias:
            st.info("Nenhuma categoria ainda. Crie a primeira acima.")
            st.stop()

        st.subheader("Existentes")
        st.dataframe(
            [
                {
                    "Categoria": c.nome,
                    "Pai": por_id[c.pai_id].nome if c.pai_id else "",
                    "Ativa": "sim" if c.ativa else "não",
                }
                for c in categorias
            ],
            hide_index=True,
            width="stretch",
        )

        st.subheader("Editar")
        alvo = st.selectbox("Categoria", list(nomes), format_func=nomes.get)
        cat = por_id[alvo]

        novo_nome = st.text_input("Renomear para", value=cat.nome, key=f"rn{alvo}")
        if st.button("Renomear"):
            executar(lambda: renomear_categoria(s, alvo, novo_nome, escopo=ESC), "Renomeada")

        opcoes_pai = [None] + [i for i in nomes if i != alvo]
        novo_pai = st.selectbox(
            "Categoria pai",
            opcoes_pai,
            index=opcoes_pai.index(cat.pai_id) if cat.pai_id in opcoes_pai else 0,
            format_func=lambda i: "— (categoria de topo)" if i is None else nomes[i],
            key=f"pai{alvo}",
        )
        if st.button("Salvar pai", disabled=novo_pai == cat.pai_id):
            executar(lambda: definir_pai(s, alvo, novo_pai, escopo=ESC), "Categoria pai atualizada")

        if st.button("Reativar" if not cat.ativa else "Desativar"):
            executar(lambda: definir_ativa(s, alvo, not cat.ativa, escopo=ESC), "Atualizada")

        st.markdown("**Mesclar** — move todas as transações desta categoria para outra e remove esta.")
        destino = st.selectbox(
            "Mesclar em",
            [i for i in nomes if i != alvo],
            format_func=nomes.get,
            index=None,
            placeholder="Escolha o destino",
        )
        if destino is not None and st.button("Mesclar", type="secondary"):
            executar(lambda: mesclar_categorias(s, alvo, destino, escopo=ESC), "Categorias mescladas")

"""Sugestões automáticas de categoria para lançamentos sem categoria. Você revisa e aceita.

Desempenho: cada bloco é um `st.fragment`, então mexer num widget de um bloco (checkbox, busca,
sensibilidade, edição de tabela) recalcula só aquele bloco, e não a página inteira. As leituras vêm
de `ui` (cache). Depois de gravar, `st.rerun()` recarrega a página toda a partir do banco.
"""

import zlib

import pandas as pd
import streamlit as st

from core.categorias import classificar_manual
from core.consultas_conta import NOMES_BANCOS
from core.sugestoes import LIMIAR_PADRAO, descricao_generica
from ui import (
    brl_md,
    busca,
    categorias_ativas,
    categorias_vistas,
    itens_do_grupo,
    lancamentos_conta_df,
    lancamentos_df,
    sessao,
    sugestoes_calculadas,
)

from core.escopo import por_nome as escopo_por_nome


def render(escopo: str = "cartao"):
    ESC = escopo_por_nome(escopo)

    AUTO_ACEITAR = 0.60  # a partir daqui a caixa "Aceitar" já vem marcada
    LIMPAR = 0  # opção "Sem categoria" do seletor de busca

    st.set_page_config(page_title="Sugestões", page_icon="💡", layout="centered")
    st.title("Sugestões de categoria")
    st.caption(
        "Comparo cada lançamento sem categoria com os que você já classificou. "
        "Nada é gravado até você confirmar; o que você aceita conta como classificação manual."
    )


    def _assinatura(descricoes) -> str:
        return format(zlib.crc32("|".join(map(str, descricoes)).encode()), "x")


    def _gravar(grupos: list[tuple[tuple[int, ...], int | None]], mensagem: str):
        """Classifica cada (ids, categoria_id) e recarrega a página inteira com os dados novos."""
        with sessao() as s:
            total = sum(classificar_manual(s, ids, categoria_id, escopo=ESC) for ids, categoria_id in grupos)
        st.session_state[f"msg_sug-{escopo}"] = mensagem.format(n=total)
        st.rerun()  # escopo "app": sai do fragmento e relê tudo


    def mostrar_sugestoes(sugestoes, n_sem_categoria):
        """Tabela editável das sugestões, com o botão de aplicar as marcadas."""
        categorias = categorias_ativas(escopo)
        por_nome = {c.nome: c.id for c in categorias}
        nome_de = {c.id: c.nome for c in categorias}

        df = pd.DataFrame(
            {
                "Aceitar": x.confianca >= AUTO_ACEITAR and not (len(x.transacao_ids) > 1 and descricao_generica(x.descricao)),
                "Data": x.data_recente,
                "Descrição": x.descricao,
                "Qtd": len(x.transacao_ids),
                "Total": x.total,
                "Categoria": nome_de[x.categoria_id],
                "Confiança": x.confianca,
                "Parecido com": x.parecido_com,
            }
            for x in sugestoes
        )
        st.caption(
            f"{len(df)} descrições sugeridas, cobrindo {int(df['Qtd'].sum())} de {n_sem_categoria} lançamentos sem categoria."
        )

        editado = st.data_editor(
            df,
            hide_index=True,
            width="stretch",
            disabled=["Data", "Descrição", "Qtd", "Total", "Confiança", "Parecido com"],
            column_config={
                "Data": st.column_config.DateColumn(format="DD/MM/YY", help="Compra mais recente do grupo"),
                "Total": st.column_config.NumberColumn(format="R$ %.2f"),
                "Categoria": st.column_config.SelectboxColumn(options=list(por_nome), required=True),
                "Confiança": st.column_config.ProgressColumn(min_value=0.0, max_value=1.0, format="percent"),
            },
            key=f"sug-{_assinatura(df['Descrição'])}",
        )

        aceitas = editado[editado["Aceitar"]]
        if st.button(f"Aplicar {len(aceitas)} sugestões", type="primary", disabled=aceitas.empty):
            # a ordem das linhas editadas é a mesma de `sugestoes`
            _gravar(
                [(sugestoes[l.Index].transacao_ids, por_nome[l.Categoria]) for l in aceitas.itertuples()],
                "{n} lançamentos classificados.",
            )


    def mostrar_sem_sugestao(resto):
        """Lançamentos sem sugestão, agrupados por descrição. Escolha a categoria na linha e aplique."""
        por_nome = {c.nome: c.id for c in categorias_ativas(escopo)}
        st.subheader(f"Sem sugestão ({sum(x.quantidade for x in resto)} lançamentos)")
        st.caption(
            "Nada parecido com o que já foi classificado nesta sensibilidade. Escolha a categoria na coluna "
            "**Categoria** das linhas que quiser e clique em Classificar. Cada linha vale para todos os "
            "lançamentos dessa descrição (coluna Qtd). Linhas sem categoria escolhida não mudam."
        )
        df = pd.DataFrame(
            {
                "Data": x.data_recente,
                "Descrição": x.exemplo,
                "Qtd": x.quantidade,
                "Total": x.total,
                "Categoria": None,
            }
            for x in resto
        )
        editado = st.data_editor(
            df,
            hide_index=True,
            width="stretch",
            disabled=["Data", "Descrição", "Qtd", "Total"],
            column_config={
                "Data": st.column_config.DateColumn(format="DD/MM/YY", help="Compra mais recente do grupo"),
                "Total": st.column_config.NumberColumn(format="R$ %.2f"),
                "Categoria": st.column_config.SelectboxColumn(options=list(por_nome), required=False),
            },
            key=f"semsug-{_assinatura(df['Descrição'])}",
        )
        escolhidas = editado[editado["Categoria"].notna()]
        n_lanc = sum(resto[i].quantidade for i in escolhidas.index)
        if st.button(
            f"Classificar {len(escolhidas)} descrições ({n_lanc} lançamentos)",
            type="primary",
            disabled=escolhidas.empty,
            key="semsug-ok",
        ):
            _gravar(
                [(resto[l.Index].transacao_ids, por_nome[l.Categoria]) for l in escolhidas.itertuples()],
                "{n} lançamentos classificados.",
            )


    def mostrar_grupo(sugestoes, resto):
        """Abre um grupo de mesma descrição e classifica lançamento por lançamento."""
        grupos = {x.descricao: x.transacao_ids for x in [*sugestoes, *resto] if len(x.transacao_ids) > 1}
        if not grupos:
            return
        st.subheader("Abrir um grupo")
        chave = f"grupo-{escopo}"
        if st.session_state.get(chave) not in grupos:  # o grupo escolhido já foi todo classificado
            st.session_state.pop(chave, None)
        escolhido = st.selectbox(
            "Grupo",
            sorted(grupos, key=lambda d: (-len(grupos[d]), d)),
            index=None,
            format_func=lambda d: f"{d} ({len(grupos[d])} lançamentos)",
            placeholder="Escolha um grupo para ver os lançamentos um a um",
            label_visibility="collapsed",
            key=chave,
        )
        if escolhido is None:
            return

        por_nome = {c.nome: c.id for c in categorias_ativas(escopo)}
        itens = itens_do_grupo(grupos[escolhido], escopo)
        rotulo_origem = "Banco" if escopo == "conta" else "Parcela"
        df = pd.DataFrame(
            {"Data": x.data, "Descrição": x.descricao, "Valor": x.valor, rotulo_origem: NOMES_BANCOS.get(x.origem, x.origem), "Categoria": None}
            for x in itens
        )
        st.caption(
            "Escolha a categoria só nas linhas que quiser; as outras não mudam. Clique no título de uma "
            "coluna para ordenar (por valor, os repetidos ficam juntos) e arraste o canto da célula "
            "para copiar a categoria para as linhas de baixo."
        )
        editado = st.data_editor(
            df,
            hide_index=True,
            width="stretch",
            disabled=["Data", "Descrição", "Valor", rotulo_origem],
            column_config={
                "Data": st.column_config.DateColumn(format="DD/MM/YY"),
                "Valor": st.column_config.NumberColumn(format="R$ %.2f"),
                "Categoria": st.column_config.SelectboxColumn(options=list(por_nome), required=False),
            },
            key=f"itens-{_assinatura([x.id for x in itens])}",
        )
        escolhidas = editado[editado["Categoria"].notna()]
        if st.button(
            f"Classificar {len(escolhidas)} de {len(itens)} lançamentos",
            type="primary",
            disabled=escolhidas.empty,
            key="grupo-ok",
        ):
            _gravar(
                [((itens[l.Index].id,), por_nome[l.Categoria]) for l in escolhidas.itertuples()],
                "{n} lançamentos classificados.",
            )


    @st.fragment
    def bloco_busca():
        """Busca livre por texto (ou valor) e classificação das linhas marcadas."""
        st.subheader("Buscar lançamentos")
        termo = st.text_input(
            "Buscar",
            placeholder="ex.: amazon · dl*uber · 22,45 · drogasil 2353",
            label_visibility="collapsed",
            key="busca-termo",
            help="Todas as palavras precisam aparecer na descrição. Ignora maiúsculas e acentos. "
            "Um número (ex.: 22,45) também casa pelo valor do lançamento.",
        )
        so_sem = st.checkbox("Só sem categoria", key="busca-so-sem")
        if not termo.strip():
            st.caption("Digite para buscar em todos os lançamentos, com ou sem categoria.")
            return

        achadas, total = busca(termo, so_sem, escopo)
        if not achadas:
            st.info("Nenhum lançamento encontrado.")
            return
        soma = sum(a["valor"] for a in achadas)
        corte_msg = f" (mostrando os {len(achadas)} mais recentes)" if total > len(achadas) else ""
        st.caption(f"{total} lançamento{'s' if total != 1 else ''} · {brl_md(soma)}{corte_msg}")

        nome_de = {c.id: c.nome for c in categorias_vistas(escopo)}
        marcar_todos = st.checkbox("Marcar todos", key="busca-todos")
        df = pd.DataFrame(
            {
                "Marcar": marcar_todos,
                "id": a["id"],
                "Data": a["data"],
                "Descrição": a["descricao"],
                "Valor": a["valor"],
                **({} if escopo == "conta" else {"Parcela": a["parcela"]}),
                "Categoria atual": nome_de.get(a["categoria_id"], "Sem categoria") if a["categoria_id"] else "Sem categoria",
            }
            for a in achadas
        )
        editado = st.data_editor(
            df,
            hide_index=True,
            width="stretch",
            disabled=["id", "Data", "Descrição", "Valor", "Parcela", "Categoria atual"],  # ausentes são ignoradas
            column_config={
                "id": None,
                "Data": st.column_config.DateColumn(format="DD/MM/YY"),
                "Valor": st.column_config.NumberColumn(format="R$ %.2f"),
            },
            key=f"busca-{termo}-{so_sem}-{marcar_todos}",
        )
        marcadas = editado[editado["Marcar"]]

        ids_cat = [c.id for c in categorias_ativas(escopo)]
        nova = st.selectbox(
            "Classificar as marcadas como",
            [None, LIMPAR, *ids_cat],
            format_func=lambda i: "— escolha —" if i is None else "Sem categoria" if i == LIMPAR else nome_de[i],
            key="busca-categoria",
        )
        if st.button(
            f"Classificar {len(marcadas)} lançamento{'s' if len(marcadas) != 1 else ''}",
            type="primary",
            disabled=marcadas.empty or nova is None,
            key="busca-ok",
        ):
            _gravar(
                [(tuple(int(i) for i in marcadas["id"]), None if nova == LIMPAR else nova)],
                "{n} lançamentos atualizados.",
            )
        st.caption(
            "Vale como classificação manual (regras não a sobrescrevem). Para tratar sempre assim, "
            "crie uma regra na página **Regras**; ela também aceita uma condição de valor."
        )


    @st.fragment
    def bloco_sugestoes():
        st.subheader("Sugestões")
        limiar = st.slider(
            "Sensibilidade mínima",
            0.10, 0.90, LIMIAR_PADRAO, 0.05,
            help="Mais baixo = mais sugestões, porém menos certeiras. A coluna Confiança mostra o quanto confiar.",
        )
        sugestoes, resto = sugestoes_calculadas(limiar, escopo)
        n_sem_categoria = sum(len(x.transacao_ids) for x in sugestoes) + sum(x.quantidade for x in resto)

        mostrar_grupo(sugestoes, resto)
        if sugestoes:
            st.subheader("Por descrição")
            mostrar_sugestoes(sugestoes, n_sem_categoria)
        else:
            st.info(
                "Sem sugestões. Classifique alguns lançamentos à mão (ou crie regras) para eu ter "
                "exemplos, ou baixe a sensibilidade acima."
            )
        if resto:
            mostrar_sem_sugestao(resto)


    if msg := st.session_state.pop(f"msg_sug-{escopo}", None):
        st.success(msg)

    bloco_busca()
    st.divider()

    if escopo == "conta":
        df_lancamentos = lancamentos_conta_df()
        df_lancamentos = df_lancamentos[~df_lancamentos["tipo"].isin(ESC.tipos_fora)]
    else:
        df_lancamentos = lancamentos_df()
    if df_lancamentos["categoria_id"].isna().any():
        bloco_sugestoes()
    else:
        st.success("Todos os lançamentos já têm categoria. 🎉")

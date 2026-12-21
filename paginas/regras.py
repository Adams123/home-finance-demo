"""Gestão de regras de classificação: criar, editar, priorizar, remover, reaplicar."""

import streamlit as st

from core.regras import (
    TIPOS_MATCH,
    RegraInvalida,
    aplicar_regras,
    criar_regra,
    descrever_valor,
    editar_regra,
    excluir_regra,
    filtrar_regras,
)
from ui import brl, categorias_ativas, categorias_vistas, previa_regra, regras_vistas, sessao

from core.escopo import por_nome as escopo_por_nome
from core.padroes_conta import criar_padroes_iniciais


def render(escopo: str = "cartao"):
    ESC = escopo_por_nome(escopo)

    ROTULO_TIPO = {"contem": "contém", "comeca_com": "começa com", "regex": "regex"}

    st.set_page_config(page_title="Regras", page_icon="⚙️", layout="centered")
    st.title("Regras de classificação")
    st.caption(
        "Uma regra casa por texto (sem diferenciar maiúsculas) com a descrição do lançamento. "
        "Número de prioridade **menor** vence. Classificações feitas à mão nunca são sobrescritas."
    )


    def executar(acao, ok: str):
        try:
            acao()
        except RegraInvalida as e:
            st.error(str(e))
        else:
            st.toast(ok)
            st.rerun()


    MODOS_VALOR = ("Qualquer valor", "Valor exato", "Faixa de valores")


    def campos_valor(chave: str, regra=None):
        """Controles da condição de valor. Devolve (valor_min, valor_max, erro_ou_None)."""
        modo_atual, lo, hi = MODOS_VALOR[0], None, None
        if regra is not None and (regra.valor_min is not None or regra.valor_max is not None):
            lo = float(regra.valor_min) if regra.valor_min is not None else None
            hi = float(regra.valor_max) if regra.valor_max is not None else None
            modo_atual = MODOS_VALOR[1] if lo is not None and lo == hi else MODOS_VALOR[2]
        modo = st.radio(
            "Condição de valor", MODOS_VALOR, index=MODOS_VALOR.index(modo_atual), horizontal=True, key=f"vm-{chave}",
            help="Além do texto, a regra só casa se o valor do lançamento bater. Útil quando a mesma loja "
            "tem compras e assinaturas: ex. Amazon de R$ 22,45 = assinatura, outros valores = compra.",
        )
        kw = dict(step=0.01, format="%.2f")
        if modo == MODOS_VALOR[0]:
            return None, None, None
        if modo == MODOS_VALOR[1]:
            v = st.number_input("Valor (R$)", value=lo, placeholder="ex.: 22,45", key=f"ve-{chave}", **kw)
            return v, v, None if v is not None else "Informe o valor exato."
        a, b = st.columns(2)
        mn = a.number_input("De (R$), inclusive", value=lo, placeholder="sem mínimo", key=f"vmin-{chave}", **kw)
        mx = b.number_input("Até (R$), inclusive", value=hi, placeholder="sem máximo", key=f"vmax-{chave}", **kw)
        if mn is None and mx is None:
            return None, None, "Informe o valor mínimo, o máximo ou os dois."
        return mn, mx, None


    if escopo == "conta":
        with st.expander("Categorias e regras sugeridas para a conta"):
            st.caption(
                "Cria categorias (Salário, Moradia, Telefonia, Alimentação...) e regras prontas a partir dos "
                "padrões do seu extrato; por exemplo, todo Pix recebido do titular ou do cônjuge vira Salário. "
                "Não duplica se você clicar de novo, e tudo pode ser editado depois."
            )
            if st.button("Criar sugeridas e aplicar"):
                with sessao() as s0:
                    r0 = criar_padroes_iniciais(s0)
                st.success(
                    f"{r0.categorias_criadas} categorias e {r0.regras_criadas} regras criadas; "
                    f"{r0.classificados} lançamentos classificados."
                )

    with sessao() as s:
        categorias = categorias_ativas(escopo)
        if not categorias:
            st.warning("Crie categorias na página **Categorias** antes de criar regras.")
            st.stop()
        nome_cat = {c.id: c.nome for c in categorias_vistas(escopo)}
        ids_ativas = [c.id for c in categorias]

        st.subheader("Nova regra")
        padrao = st.text_input("Padrão", placeholder="ex.: ifd*")
        c1, c2, c3 = st.columns(3)
        tipo = c1.selectbox("Tipo", TIPOS_MATCH, format_func=ROTULO_TIPO.get)
        cat = c2.selectbox("Categoria", ids_ativas, format_func=nome_cat.get)
        prio = c3.number_input("Prioridade", min_value=0, value=100, step=10)
        vmin, vmax, erro_valor = campos_valor("nova")
        if vmin is not None or vmax is not None:
            st.caption(
                "Regra com valor é mais específica: dê a ela prioridade **menor** (ex.: 50) que a regra "
                "geral do mesmo texto (100), senão a geral vence."
            )

        if padrao.strip() and not erro_valor:
            try:
                n, ja_classificadas, amostra = previa_regra(padrao, tipo, vmin, vmax, escopo=escopo)
            except RegraInvalida as e:
                st.error(str(e))
            else:
                st.caption(f"Casaria com **{n}** lançamentos ainda não classificados à mão.")
                if ja_classificadas:
                    st.caption(
                        f"Desses, **{ja_classificadas}** já têm categoria por outra regra e continuam como estão "
                        "(coluna **Regra atual**)."
                    )
                if amostra:
                    st.dataframe(
                        [
                            {"Descrição": a["descricao"], "Valor": brl(a["valor"]), "Regra atual": a["atual"] or "—"}
                            for a in amostra
                        ],
                        hide_index=True,
                        width="stretch",
                    )
        if erro_valor:
            st.warning(erro_valor)
        if st.button("Criar regra e aplicar", type="primary", disabled=not padrao.strip() or bool(erro_valor)):
            def criar():
                criar_regra(s, padrao, cat, tipo, int(prio), valor_min=vmin, valor_max=vmax, escopo=ESC)
                r = aplicar_regras(s, escopo=ESC)
                st.session_state[f"msg-{escopo}"] = f"Regra criada: {r.classificadas} lançamentos classificados."
            executar(criar, "Regra criada")
        if msg := st.session_state.pop(f"msg-{escopo}", None):
            st.success(msg)

        regras = list(regras_vistas(escopo))
        st.subheader("Regras existentes")
        if not regras:
            st.info("Nenhuma regra ainda.")
            st.stop()
        termo = st.text_input(
            "Buscar regra", placeholder="nome da regra ou categoria", key=f"filtro-regra-{escopo}"
        )
        regras = filtrar_regras(regras, nome_cat, termo)
        if not regras:
            st.info("Nenhuma regra com esse nome.")
        else:
            st.dataframe(
                [
                    {
                        "Prioridade": r.prioridade,
                        "Padrão": r.padrao,
                        "Tipo": ROTULO_TIPO[r.tipo_match],
                        "Valor": descrever_valor(r),
                        "Categoria": nome_cat.get(r.categoria_id, "?"),
                    }
                    for r in regras
                ],
                hide_index=True,
                width="stretch",
            )

            st.subheader("Editar")
            alvo = st.selectbox(
                "Regra",
                [r.id for r in regras],
                format_func=lambda i: next(
                    f"{r.padrao}{' · ' + descrever_valor(r) if descrever_valor(r) else ''} → {nome_cat.get(r.categoria_id)}"
                    for r in regras if r.id == i
                ),
            )
            r = next(x for x in regras if x.id == alvo)
            e_padrao = st.text_input("Padrão", value=r.padrao, key=f"p{alvo}")
            e1, e2, e3 = st.columns(3)
            e_tipo = e1.selectbox("Tipo", TIPOS_MATCH, index=TIPOS_MATCH.index(r.tipo_match),
                                  format_func=ROTULO_TIPO.get, key=f"t{alvo}")
            opcoes = ids_ativas if r.categoria_id in ids_ativas else [r.categoria_id, *ids_ativas]
            e_cat = e2.selectbox("Categoria", opcoes, index=opcoes.index(r.categoria_id),
                                 format_func=nome_cat.get, key=f"c{alvo}")
            e_prio = e3.number_input("Prioridade", min_value=0, value=r.prioridade, step=10, key=f"pr{alvo}")
            e_vmin, e_vmax, e_erro = campos_valor(f"edit{alvo}", r)
            if e_erro:
                st.warning(e_erro)
            b1, b2 = st.columns(2)
            if b1.button("Salvar alterações", disabled=bool(e_erro)):
                executar(lambda: editar_regra(s, alvo, padrao=e_padrao, tipo_match=e_tipo,
                                              categoria_id=e_cat, prioridade=int(e_prio),
                                              valor_min=e_vmin, valor_max=e_vmax, escopo=ESC),
                         "Regra atualizada — use 'Reaplicar' para refletir nas transações")
            # Remover não tem volta, então pede um segundo clique.
            with b2.popover("Remover"):
                st.caption(
                    f"Apagar a regra **{r.padrao}**? Os lançamentos já classificados por ela mantêm a categoria."
                )
                if st.button("Confirmar remoção", key=f"rm{alvo}", type="primary"):
                    executar(lambda: excluir_regra(s, alvo, escopo=ESC), "Regra removida")

        st.subheader("Reaplicar")
        reav = st.checkbox(
            "Reavaliar também o que já foi classificado por regra",
            help="Use depois de editar, priorizar ou remover regras. Lançamentos que não casam "
            "com nenhuma regra voltam para 'Sem categoria'. Classificações manuais não mudam.",
        )
        if st.button("Reaplicar regras"):
            res = aplicar_regras(s, reavaliar_regras=reav, escopo=ESC)
            st.success(f"{res.classificadas} classificados, {res.limpas} voltaram para 'Sem categoria'.")

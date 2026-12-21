"""Sincroniza a seleção de um gráfico de barras com o dropdown "Ver lançamentos de".

Clicar numa barra preenche o dropdown; escolher no dropdown realça a barra. É lógica pura sobre um
mapeamento tipo `st.session_state`, sem importar o Streamlit, para ser testável sem navegador.

Como funciona (cada rodada do script):
1. `antes_do_grafico`: se o dropdown foi mexido, ele manda. A seleção vira a dele e o gráfico ganha
   uma chave nova (versão), descartando o clique antigo que o navegador ainda guarda.
2. O gráfico é desenhado com a barra `selecionada` realçada.
3. `depois_do_grafico`: se o clique mudou desde a última vez (inclusive clicar de novo na mesma
   barra para desmarcar), a seleção vira a do clique e o dropdown é preenchido. Isso acontece antes
   de o dropdown ser criado na rodada, que é quando o Streamlit permite alterar o valor dele.
"""

from __future__ import annotations

from collections.abc import MutableMapping


def _chaves(chave: str) -> tuple[str, str, str, str]:
    return f"ver-{chave}", f"{chave}:sel", f"{chave}:ver", f"{chave}:ult"


def antes_do_grafico(estado: MutableMapping, chave: str, opcoes: list[str]) -> tuple[str | None, int]:
    """Devolve (barra a realçar, versão para a chave do gráfico). `opcoes`: rótulos das barras."""
    dd_key, sel_key, ver_key, ult_key = _chaves(chave)
    atual = estado.get(sel_key)
    if atual not in opcoes:  # a barra sumiu (mudou o mês ou os filtros)
        atual = None
    dropdown = estado.get(dd_key)
    if dropdown not in opcoes:
        dropdown = None
        estado[dd_key] = None  # um valor que não existe mais nas opções quebraria o selectbox
    if dropdown != atual:  # o usuário mexeu no dropdown: ele manda
        estado[ver_key] = estado.get(ver_key, 0) + 1
        estado[ult_key] = None
        atual = dropdown
    estado[sel_key] = atual
    return atual, estado.get(ver_key, 0)


def depois_do_grafico(estado: MutableMapping, chave: str, rotulo_clicado: str | None, opcoes: list[str]) -> str | None:
    """Aplica um clique novo (se houver) e devolve a barra selecionada. Chame antes de criar o dropdown."""
    dd_key, sel_key, _, ult_key = _chaves(chave)
    if rotulo_clicado not in opcoes:
        rotulo_clicado = None
    if rotulo_clicado != estado.get(ult_key):  # clique novo, ou desmarcação
        estado[ult_key] = rotulo_clicado
        estado[sel_key] = rotulo_clicado
        estado[dd_key] = rotulo_clicado
    return estado.get(sel_key)

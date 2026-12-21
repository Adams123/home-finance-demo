"""Nomes do titular e do cônjuge, usados para reconhecer salário e transferências entre as suas contas.

Configuração: variável `TITULARES` (ou o mesmo nome em st.secrets), nomes separados por vírgula, na ordem
titular, cônjuge. O padrão mantém o comportamento original. No extrato o nome aparece sem acento e,
no Banco do Brasil, completo (até os 11 primeiros caracteres, o que tolera nomes truncados)."""

from __future__ import annotations

import os
import re
import unicodedata
from functools import lru_cache

PADRAO = "Marcos,Beatriz Lima"


def _chave(texto: str) -> str:
    sem = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem.lower()).strip()


def nomes() -> list[str]:
    bruto = os.environ.get("TITULARES") or PADRAO
    return [n.strip() for n in bruto.split(",") if n.strip()]


def nome_exibicao(i: int) -> str:
    """Primeiro nome do titular (0) ou do cônjuge (1), para rótulos."""
    lista = nomes()
    return lista[i].split()[0] if i < len(lista) else ("Titular" if i == 0 else "Cônjuge")


def primeiros() -> list[str]:
    """Primeiro nome de cada um, como no Itaú: `pix transf <nome>`."""
    return [_chave(n).split()[0] for n in nomes()]


def completos() -> list[str]:
    """Nome para casar no Banco do Brasil (`pix - recebido <nome completo>`)."""
    return [_chave(n)[:11].rstrip() for n in nomes()]


@lru_cache(maxsize=8)
def _padrao_nomeia(primeiros_: tuple[str, ...], completos_: tuple[str, ...]) -> re.Pattern:
    p = "|".join(map(re.escape, primeiros_))
    c = "|".join(map(re.escape, completos_))
    return re.compile(rf"^(pix transf ({p})|(pix - |ted).*\b({c}))")


def nomeia_titular(descricao_normalizada: str) -> bool:
    return bool(_padrao_nomeia(tuple(primeiros()), tuple(completos())).match(descricao_normalizada))

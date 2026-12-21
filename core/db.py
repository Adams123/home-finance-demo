"""Engine e sessão. A URL vem de DATABASE_URL (ou é injetada pela UI a partir de st.secrets)."""

from __future__ import annotations

import os

from dotenv import load_dotenv
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine

from core import models  # noqa: F401  (registra as tabelas no metadata)


def normalizar_url(url: str) -> str:
    """Neon entrega 'postgresql://'; força o driver psycopg 3."""
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+psycopg://" + url[len(prefixo):]
    return url


def get_engine(url: str | None = None) -> Engine:
    load_dotenv(".env.local")  # dev local; no deploy a URL vem de st.secrets / ambiente
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL não definida (veja .env.example).")
    return create_engine(normalizar_url(url), pool_pre_ping=True, pool_recycle=240)


def criar_tabelas(engine: Engine) -> None:
    """Atalho para testes/dev local. Em produção use `alembic upgrade head`."""
    SQLModel.metadata.create_all(engine)


def sessao(engine: Engine) -> Session:
    return Session(engine)

"""Gestión de motor y sesiones SQLAlchemy 2.0 con echo=False estricto (Cero PII en logs SQL)."""

from __future__ import annotations

from collections.abc import Generator
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.models import Base

_ENGINES: dict[str, Engine] = {}
_SESSION_FACTORIES: dict[str, sessionmaker[Session]] = {}


def get_engine() -> Engine:
    """Obtiene o inicializa el motor SQLAlchemy según DATABASE_URL actual (echo=False siempre)."""
    db_url = get_settings().database_url
    if db_url not in _ENGINES:
        connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
        _ENGINES[db_url] = create_engine(
            db_url,
            echo=False,  # Regla estricta: jamás volcar parámetros SQL en consola
            future=True,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
    return _ENGINES[db_url]


def get_session_factory() -> sessionmaker[Session]:
    """Devuelve la factoría de sesiones vinculada al motor activo."""
    db_url = get_settings().database_url
    if db_url not in _SESSION_FACTORIES:
        _SESSION_FACTORIES[db_url] = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _SESSION_FACTORIES[db_url]


def init_db() -> None:
    """Crea las tablas si no existen en el almacén local/on-premise."""
    Base.metadata.create_all(bind=get_engine())


def get_db() -> Generator[Session, None, None]:
    """Dependencia FastAPI para inyección transaccional de sesión."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()

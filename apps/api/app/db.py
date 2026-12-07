from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_engine_url = None
_SessionLocal = None


def get_engine():
    global _engine, _engine_url, _SessionLocal
    settings = get_settings()
    url = settings.gatehouse_database_url
    if _engine is None or _engine_url != url:
        connect_args = {}
        if url.startswith('sqlite'):
            connect_args = {'check_same_thread': False}
        _engine = create_engine(url, connect_args=connect_args)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False)
        _engine_url = url
    return _engine


def init_db():
    Base.metadata.create_all(bind=get_engine())


def get_db():
    get_engine()
    db = _SessionLocal()
    try:
        yield db
    finally:
        db.close()

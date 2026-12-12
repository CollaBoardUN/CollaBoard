"""Conexión a la base de datos con SQLAlchemy 2.

P4 · P1 Load Balancer (ADR 0022): collaboration-api corre con N réplicas activas
contra el mismo board-db, así que cada réplica dimensiona su pool para que la suma
quepa en `max_connections` de PostgreSQL (100 por defecto):

    N x (DB_POOL_SIZE + DB_MAX_OVERFLOW + OUTBOX_DB_POOL_SIZE) = 3 x (15 + 10 + 2) = 81

Los endpoints son síncronos y corren en el threadpool de AnyIO. Para que un hilo
nunca espere una conexión (el bloqueo `idle in transaction` del estudio de
rendimiento del P3, que se repetía con carga sostenida):
  - cada turno del threadpool devuelve su conexión al terminar: la dependencia de
    permisos con `end_read_transaction` y el endpoint con `ReleaseSessionRoute`
    (routing.py), antes de serializar la respuesta;
  - `main.py` acota el threadpool a APP_THREADPOOL_TOKENS < DB_POOL_SIZE +
    DB_MAX_OVERFLOW, así siempre hay una conexión libre para cada hilo.
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import (
    DATABASE_URL,
    DB_MAX_OVERFLOW,
    DB_POOL_SIZE,
    DB_POOL_TIMEOUT_SECONDS,
    OUTBOX_DB_POOL_SIZE,
)

_IS_SQLITE = DATABASE_URL.startswith("sqlite")

# SQLite (solo para tests) necesita este parámetro; PostgreSQL no.
_connect_args = {"check_same_thread": False} if _IS_SQLITE else {}

# P4 R1: usar ambos hosts únicamente con el overlay de replicación.
# libpq escoge el nodo read-write; el pool principal y el de outbox comparten
# el selector, preservando tamaños y pool_pre_ping definidos por P1.
if not _IS_SQLITE and os.getenv("BOARD_DB_R1_ENABLED", "false").lower() == "true":
    _connect_args = {
        "host": "board-db,board-db-replica",
        "port": "5432,5432",
        "target_session_attrs": "read-write",
        "connect_timeout": 2,
    }



def _pool_args(pool_size: int, max_overflow: int) -> dict[str, object]:
    if _IS_SQLITE:
        return {}
    return {
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_timeout": DB_POOL_TIMEOUT_SECONDS,
        # Descarta conexiones muertas (reinicio o failover de board-db) antes de usarlas.
        "pool_pre_ping": True,
    }


engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    **_pool_args(DB_POOL_SIZE, DB_MAX_OVERFLOW),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

# Pool propio del despachador de outbox: el trabajo en segundo plano no compite
# con el tráfico HTTP por las conexiones del pool principal.
outbox_engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    **_pool_args(OUTBOX_DB_POOL_SIZE, 0),
)
OutboxSessionLocal = sessionmaker(bind=outbox_engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Clase madre de todos los modelos (tablas)."""


def end_read_transaction(db: Session) -> None:
    """Termina la transacción de solo lectura y devuelve la conexión al pool.

    Para dependencias que consultan la BD en un turno del threadpool distinto al del
    endpoint (p. ej. `require_action`): sin esto la petición retiene la conexión
    mientras espera un hilo para el endpoint (ver routing.py). Con
    expire_on_commit=False los objetos siguen cargados y ligados a la sesión; el
    endpoint abre otra transacción si vuelve a consultar. No hace nada si hay cambios
    sin guardar.
    """
    if db.in_transaction() and not (db.new or db.dirty or db.deleted):
        db.commit()


def get_db():
    """Dependencia de FastAPI: abre una sesión por petición y la cierra al final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

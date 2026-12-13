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

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import (
    APP_THREADPOOL_TOKENS,
    BOARD_DB_READ_HOSTS,
    BOARD_DB_READ_REPLICAS_ENABLED,
    DATABASE_URL,
    DB_MAX_OVERFLOW,
    DB_POOL_SIZE,
    DB_POOL_TIMEOUT_SECONDS,
    DB_READ_MAX_OVERFLOW,
    DB_READ_POOL_SIZE,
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

# P4 · Lecturas en el standby (Maintain multiple copies of data, sobre el hot standby
# de R1). Con un solo primario, board-db es el cuello de botella de GET /api/boards
# (prueba de rodilla, rendimiento/rodilla/) mientras el standby de R1 está ocioso.
# Las peticiones GET/HEAD usan este pool, que reparte cada conexión NUEVA al azar
# entre los hosts de lectura (libpq >= 16: load_balance_hosts=random) y acepta
# cualquiera (target_session_attrs=any): primario o standby. Si un host no responde,
# libpq prueba el siguiente, así que tras un failover de R1 las lecturas siguen.
#  - Consistencia: con la replicación síncrona de R1 (synchronous_commit=remote_apply)
#    un COMMIT confirmado ya está aplicado en el standby, así que un GET posterior lo
#    ve aunque caiga en el standby. Con replicación asíncrona habría lecturas atrasadas.
#  - Ningún GET escribe (lo comprueban los tests): en el standby fallaría por ser de
#    solo lectura.
#  - Pool >= threadpool, igual que el de escrituras: ningún hilo espera una conexión.
READ_REPLICAS_ACTIVE = (
    not _IS_SQLITE
    and BOARD_DB_READ_REPLICAS_ENABLED
    and os.getenv("BOARD_DB_R1_ENABLED", "false").lower() == "true"
)
if READ_REPLICAS_ACTIVE:
    if DB_READ_POOL_SIZE + DB_READ_MAX_OVERFLOW < APP_THREADPOOL_TOKENS:
        raise ValueError(
            "DB_READ_POOL_SIZE + DB_READ_MAX_OVERFLOW debe ser >= APP_THREADPOOL_TOKENS "
            f"({DB_READ_POOL_SIZE} + {DB_READ_MAX_OVERFLOW} < {APP_THREADPOOL_TOKENS})"
        )
    _read_hosts = [h.strip() for h in BOARD_DB_READ_HOSTS.split(",") if h.strip()]
    read_engine = create_engine(
        DATABASE_URL,
        connect_args={
            "host": ",".join(_read_hosts),
            "port": ",".join("5432" for _ in _read_hosts),
            "target_session_attrs": "any",
            "load_balance_hosts": "random",
            "connect_timeout": 2,
        },
        **_pool_args(DB_READ_POOL_SIZE, DB_READ_MAX_OVERFLOW),
    )
    ReadSessionLocal = sessionmaker(bind=read_engine, autoflush=False, expire_on_commit=False)
else:
    read_engine = engine
    ReadSessionLocal = SessionLocal

_READ_METHODS = frozenset({"GET", "HEAD"})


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


def get_db(request: Request):
    """Dependencia de FastAPI: abre una sesión por petición y la cierra al final.

    GET/HEAD usan el pool de lectura (primario o standby, si está activo); el resto,
    el primario. La dependencia se resuelve una vez por petición, así que el endpoint
    y sus dependencias de permisos comparten la misma sesión.
    """
    db = ReadSessionLocal() if request.method in _READ_METHODS else SessionLocal()
    try:
        yield db
    finally:
        db.close()

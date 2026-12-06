"""P4 · P1 Load Balancer: el outbox con varias réplicas no entrega un evento dos veces.

Simula N réplicas de collaboration-api: N despachadores en hilos distintos, cada uno
con su propia conexión, compiten por los mismos eventos pendientes. Con
`FOR UPDATE SKIP LOCKED` cada evento se entrega exactamente una vez.

Necesita PostgreSQL (SQLite no tiene bloqueo de filas): se omite si los tests corren
sobre SQLite. Para ejecutarla:
    TEST_DATABASE_URL=postgresql+psycopg://... pytest tests/test_outbox_replicas.py
"""

import asyncio
import threading
from collections import Counter

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app import outbox
from app.config import DATABASE_URL
from app.database import SessionLocal
from app.models import OutboxEvent, OutboxStatus, utcnow
from app.outbox import KIND_NOTIFICATION, dispatch_pending_once

pytestmark = pytest.mark.skipif(
    not DATABASE_URL.startswith("postgresql"),
    reason="SKIP LOCKED solo existe en PostgreSQL",
)

REPLICAS = 3
EVENTS = 60
BATCH = 7  # lotes pequeños: obliga a varias rondas que se solapan entre réplicas


def _seed_events() -> list[str]:
    now = utcnow()
    ids = [f"evt-lb-{i:03d}" for i in range(EVENTS)]
    with SessionLocal() as db:
        db.add_all(
            OutboxEvent(
                event_id=event_id,
                kind=KIND_NOTIFICATION,
                board_id="board-lb",
                method="POST",
                target_url="http://notification-api:8080/internal/events",
                payload={"event_id": event_id},
                status=OutboxStatus.pending.value,
                attempts=0,
                next_attempt_at=now,
            )
            for event_id in ids
        )
        db.commit()
    return ids


def test_n_replicas_entregan_cada_evento_una_sola_vez(monkeypatch):
    ids = _seed_events()

    # Un pool con conexión propia por "réplica" (en producción cada réplica es un proceso).
    engine = create_engine(DATABASE_URL, pool_size=REPLICAS, max_overflow=0)
    monkeypatch.setattr(
        outbox,
        "OutboxSessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )

    deliveries: list[tuple[str, int]] = []
    lock = threading.Lock()
    start = threading.Barrier(REPLICAS)
    errors: list[BaseException] = []

    def replica(replica_no: int) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            event_id = request.headers["X-Event-Id"]
            with lock:
                deliveries.append((event_id, replica_no))
            await asyncio.sleep(0.005)  # latencia de red: mantiene el lote bloqueado
            return httpx.Response(202)

        async def run() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                start.wait()
                while await dispatch_pending_once(client, limit=BATCH, ignore_schedule=True):
                    pass

        try:
            asyncio.run(run())
        except BaseException as exc:  # pragma: no cover - se reporta abajo
            errors.append(exc)

    threads = [threading.Thread(target=replica, args=(n,)) for n in range(REPLICAS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    engine.dispose()

    assert not errors, errors
    per_event = Counter(event_id for event_id, _ in deliveries)
    duplicated = {e: c for e, c in per_event.items() if c > 1}
    assert duplicated == {}, f"eventos entregados más de una vez: {duplicated}"
    assert set(per_event) == set(ids)

    with SessionLocal() as db:
        pending = db.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.status != OutboxStatus.sent.value)
        )
    assert pending == 0

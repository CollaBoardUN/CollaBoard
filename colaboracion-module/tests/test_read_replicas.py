"""P4 · Lecturas en el standby: GET/HEAD usan el pool de lectura y ninguno escribe.

En producción el pool de lectura puede caer en el hot standby de R1, que es de solo
lectura: un GET que escribiera respondería 500. Aquí el pool de lectura se sustituye
por uno que rechaza cualquier escritura y se recorren todas las rutas GET de la API.
"""

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

import app.database as database
from app.main import app

from .conftest import invite, join, service_headers


class EscrituraEnLectura(AssertionError):
    pass


@pytest.fixture
def lectura_estricta(monkeypatch):
    """Pool de lectura que falla ante cualquier escritura y registra su uso."""
    usadas: list[str] = []
    factory = sessionmaker(bind=database.engine, autoflush=False, expire_on_commit=False)

    @event.listens_for(factory, "before_flush")
    def _no_flush(session, _ctx, _instances):  # noqa: ANN001
        if session.new or session.dirty or session.deleted:
            raise EscrituraEnLectura("un GET intentó escribir en la BD")

    @event.listens_for(factory, "after_begin")
    def _marca(_session, _tx, _conn):  # noqa: ANN001
        usadas.append("lectura")

    monkeypatch.setattr(database, "ReadSessionLocal", factory)
    return usadas


def test_get_usa_pool_de_lectura_y_post_el_primario(client, ana, lectura_estricta):
    r = client.post("/boards", json={"name": "Escritura"}, headers=ana)
    assert r.status_code == 201
    assert lectura_estricta == []  # el POST no tocó el pool de lectura

    r = client.get("/boards", headers=ana)
    assert r.status_code == 200
    assert [b["name"] for b in r.json()] == ["Escritura"]
    assert lectura_estricta  # el GET sí


def test_ninguna_ruta_get_escribe(client, ana, beto, board, lectura_estricta):
    inv = invite(client, ana, board["id"], "editor")
    join(client, beto, inv["token"])
    bid = board["id"]
    llamadas = {
        "/boards": ana,
        "/boards/{board_id}": ana,
        "/boards/{board_id}/members": ana,
        "/boards/{board_id}/invites": ana,
        "/invites/{token}": beto,
        "/internal/boards/{board_id}/access": service_headers("beto", "Beto"),
        "/internal/boards/{board_id}/recipients": service_headers("ana", "Ana"),
        "/internal/policy": service_headers("ana", "Ana"),
        "/health": {},
    }
    rutas_get = {
        r.path for r in app.routes
        if isinstance(r, APIRoute) and "GET" in r.methods and not r.path.startswith("/dev")
    }
    # Si alguien añade un GET nuevo, este test obliga a cubrirlo aquí.
    assert rutas_get <= set(llamadas), f"rutas GET sin cubrir: {rutas_get - set(llamadas)}"
    for ruta, headers in llamadas.items():
        url = ruta.format(board_id=bid, token=inv["token"])
        r = client.get(url, headers=headers)
        assert r.status_code < 500, f"GET {url}: {r.status_code} {r.text}"


def test_sin_overlay_r1_el_pool_de_lectura_es_el_primario():
    # Los tests corren sin BOARD_DB_R1_ENABLED: lecturas y escrituras van al mismo pool.
    assert database.READ_REPLICAS_ACTIVE is False
    assert database.read_engine is database.engine

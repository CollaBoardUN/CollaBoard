"""Tests de interoperabilidad (P4 · I1): adaptador JSON Canvas 1.0, endpoints y contrato."""

import json

import pytest
from pydantic import ValidationError

from app.adapters.json_canvas import (
    MEDIA_TYPE,
    CanvasImportError,
    JsonCanvasDocument,
    from_json_canvas,
    to_json_canvas,
)
from app.database import SessionLocal
from app.persistence.store import list_versions, load_state
from app.routers.interoperability import negotiate

from .conftest import auth, invite, join
from .test_persistence import clean_rooms, save, ws_url  # noqa: F401
from .test_versions import until


def element(eid: str, kind: str, **extra) -> dict:
    return {
        "id": eid,
        "type": kind,
        "x": 10,
        "y": 20,
        "width": 100,
        "height": 60,
        "fillColor": "transparent",
        "strokeColor": "#1F5FD6",
        "strokeWidth": 2,
        "authorId": "ana",
        **extra,
    }


# Un tablero con todos los tipos de la Pizarra, coordenadas con decimales y un conector
# (flecha que une el lado derecho del rectángulo con el izquierdo de la nota).
NATIVE = [
    element("r1", "rectangle", x=100.25, y=120.5, width=200, height=80, text="Hola"),
    element("n1", "sticky", x=400, y=100, width=150, height=150, fillColor="#FEF08A", text="Nota"),
    element("c1", "circle", x=50, y=300, width=80, height=40),
    element("t1", "triangle", x=200, y=300, width=60, height=60, strokeColor="#D62828"),
    element("s1", "star", x=300, y=300, width=70, height=70, text="★"),
    element("p1", "pencil", x=5.5, y=6.5, width=0, height=0, points=[0, 0, 10, 4, 20, -3]),
    element("l1", "line", x=600, y=50, width=-40, height=90, points=[0, 0, -40, 90]),
    element(
        "a1", "arrow", x=300, y=161, width=100, height=14, points=[0, 0, 100, 14], text="conecta"
    ),
]


def roundtrip(document: dict) -> dict:
    parsed = JsonCanvasDocument.model_validate(document)
    return to_json_canvas(from_json_canvas(parsed, "beto"))


# ------------------------------------------------------------------ adaptador


def test_exporta_nodos_y_aristas_del_estandar():
    doc = to_json_canvas(NATIVE)
    assert [n["id"] for n in doc["nodes"]] == ["r1", "n1", "c1", "t1", "s1", "p1", "l1"]
    assert all(n["type"] == "text" for n in doc["nodes"])
    for node in doc["nodes"]:
        for key in ("x", "y", "width", "height"):
            assert isinstance(node[key], int)
        assert node["width"] > 0 and node["height"] > 0
    rect, note, circle = doc["nodes"][0], doc["nodes"][1], doc["nodes"][2]
    assert (rect["x"], rect["y"], rect["width"], rect["height"]) == (100, 121, 200, 80)
    assert rect["text"] == "Hola" and rect["color"] == "#1F5FD6"
    assert note["color"] == "#FEF08A"  # en las notas manda el relleno
    assert (circle["x"], circle["y"], circle["width"]) == (50, 280, 80)  # caja del círculo
    assert doc["edges"] == [
        {
            "id": "a1",
            "fromNode": "r1",
            "fromSide": "right",
            "fromEnd": "none",
            "toNode": "n1",
            "toSide": "left",
            "toEnd": "arrow",
            "color": "#1F5FD6",
            "label": "conecta",
            "collaboard": doc["edges"][0]["collaboard"],
        }
    ]


def test_no_exporta_el_id_del_autor():
    assert "authorId" not in json.dumps(to_json_canvas(NATIVE))


def test_sin_extension_es_estandar_puro():
    doc = to_json_canvas(NATIVE, include_extension=False)
    assert "collaboard" not in json.dumps(doc)


def test_ida_y_vuelta_identica():
    first = to_json_canvas(NATIVE)
    assert roundtrip(first) == first
    imported = from_json_canvas(JsonCanvasDocument.model_validate(first), "beto")
    originals = {e["id"]: {k: v for k, v in e.items() if k != "authorId"} for e in NATIVE}
    for el in imported:
        assert el["authorId"] == "beto"
        assert {k: v for k, v in el.items() if k != "authorId"} == originals[el["id"]]


EXTERNAL = {
    "nodes": [
        {
            "id": "g",
            "type": "group",
            "x": -50,
            "y": -50,
            "width": 700,
            "height": 400,
            "label": "Sprint",
            "color": "6",
        },
        {
            "id": "a",
            "type": "text",
            "x": 0,
            "y": 0,
            "width": 250,
            "height": 60,
            "text": "# Idea",
            "color": "#0F0",
        },
        {
            "id": "b",
            "type": "link",
            "x": 400,
            "y": 200,
            "width": 200,
            "height": 80,
            "url": "https://jsoncanvas.org",
        },
        {
            "id": "c",
            "type": "file",
            "x": 0,
            "y": 200,
            "width": 200,
            "height": 80,
            "file": "notas/plan.md",
            "subpath": "#Objetivo",
        },
    ],
    "edges": [
        {"id": "e1", "fromNode": "a", "toNode": "b", "label": "enlaza"},
        {
            "id": "e2",
            "fromNode": "a",
            "fromSide": "bottom",
            "toNode": "c",
            "toSide": "top",
            "toEnd": "none",
            "color": "1",
        },
        {"id": "e3", "fromNode": "c", "toNode": "b", "fromEnd": "arrow", "toEnd": "none"},
    ],
    "propiedadDeOtraHerramienta": True,
}


def test_importa_documento_de_otra_herramienta():
    els = {e["id"]: e for e in from_json_canvas(JsonCanvasDocument.model_validate(EXTERNAL), "u")}
    assert els["g"]["type"] == "rectangle" and els["g"]["text"] == "Sprint"
    assert els["g"]["strokeColor"] == "#A882FF"  # color predefinido "6"
    assert els["a"]["type"] == "sticky" and els["a"]["fillColor"] == "#00FF00"
    assert els["b"]["text"] == "https://jsoncanvas.org"
    assert els["c"]["text"] == "notas/plan.md#Objetivo"
    # e1: sin lados -> se eligen los que se miran; punta al final (toEnd por defecto)
    assert els["e1"]["type"] == "arrow" and els["e1"]["text"] == "enlaza"
    assert (els["e1"]["x"], els["e1"]["y"]) == (250, 30)  # lado derecho de "a"
    assert els["e1"]["points"] == [0, 0, 150, 210]  # hasta el lado izquierdo de "b"
    assert els["e2"]["type"] == "line" and els["e2"]["strokeColor"] == "#FB464C"
    assert els["e2"]["points"] == [0, 0, -25, 140]
    # e3: la punta está en el origen -> la flecha se invierte
    assert els["e3"]["type"] == "arrow"
    assert (els["e3"]["x"], els["e3"]["y"]) == (400, 240)


def test_reexportar_documento_externo_conserva_nodos_y_aristas():
    doc = roundtrip(EXTERNAL)
    by_id = {n["id"]: n for n in doc["nodes"]}
    for node in EXTERNAL["nodes"]:
        out = by_id[node["id"]]
        assert (out["x"], out["y"], out["width"], out["height"]) == (
            node["x"],
            node["y"],
            node["width"],
            node["height"],
        )
    assert by_id["a"]["text"] == "# Idea"
    edges = {e["id"]: e for e in doc["edges"]}
    assert set(edges) == {"e1", "e2", "e3"}
    assert (edges["e1"]["fromNode"], edges["e1"]["toNode"], edges["e1"]["label"]) == (
        "a",
        "b",
        "enlaza",
    )
    assert (edges["e2"]["fromSide"], edges["e2"]["toSide"], edges["e2"]["toEnd"]) == (
        "bottom",
        "top",
        "none",
    )
    assert (edges["e3"]["fromNode"], edges["e3"]["toNode"]) == ("b", "c")  # misma flecha, invertida
    assert roundtrip(doc) == doc  # desde aquí, idéntico


def test_cambios_hechos_en_otra_herramienta_mandan_sobre_la_extension():
    doc = to_json_canvas(NATIVE)
    rect = doc["nodes"][0]
    rect["x"] += 50  # la movieron
    rect["text"] = "Editado fuera"
    rect["color"] = "4"
    pencil = doc["nodes"][5]
    pencil["width"] *= 2  # la estiraron al doble
    els = {e["id"]: e for e in from_json_canvas(JsonCanvasDocument.model_validate(doc), "u")}
    assert els["r1"]["x"] == 150 and els["r1"]["y"] == 120.5  # se movió sin redimensionar
    assert els["r1"]["width"] == 200
    assert els["r1"]["text"] == "Editado fuera" and els["r1"]["strokeColor"] == "#44CF6E"
    assert els["p1"]["points"][4] == pytest.approx(40)  # 20 px de ancho -> 40 px
    # La arista sigue a los lados de sus nodos, aunque uno se haya movido.
    assert (els["a1"]["x"], els["a1"]["y"]) == (350, 161)


@pytest.mark.parametrize(
    ("document", "where"),
    [
        ({"nodes": [{"id": "a", "type": "text", "x": 0, "y": 0, "width": 1, "height": 1}]}, "text"),
        (
            {"nodes": [{"id": "a", "type": "otro", "x": 0, "y": 0, "width": 1, "height": 1}]},
            "nodes",
        ),
        (
            {
                "nodes": [
                    {
                        "id": "a",
                        "type": "text",
                        "text": "",
                        "x": 0.5,
                        "y": 0,
                        "width": 1,
                        "height": 1,
                    }
                ]
            },
            "x",
        ),
        (
            {
                "nodes": [
                    {
                        "id": "a",
                        "type": "text",
                        "text": "",
                        "x": "1",
                        "y": 0,
                        "width": 1,
                        "height": 1,
                    }
                ]
            },
            "x",
        ),
        (
            {
                "nodes": [
                    {"id": "a", "type": "text", "text": "", "x": 0, "y": 0, "width": 0, "height": 1}
                ]
            },
            "width",
        ),
        (
            {
                "nodes": [
                    {
                        "id": "a",
                        "type": "text",
                        "text": "",
                        "x": 0,
                        "y": 0,
                        "width": 1,
                        "height": 1,
                        "color": "rojo",
                    }
                ]
            },
            "color",
        ),
        ({"edges": [{"id": "e", "fromNode": "a", "toNode": "b", "toEnd": "flecha"}]}, "toEnd"),
        ({"nodes": "no-es-lista"}, "nodes"),
    ],
)
def test_esquema_invalido(document, where):
    with pytest.raises(ValidationError) as info:
        JsonCanvasDocument.model_validate(document)
    assert where in json.dumps([e["loc"] for e in info.value.errors()])


def test_ids_repetidos_y_referencias_rotas():
    doc = JsonCanvasDocument.model_validate(
        {
            "nodes": [
                {"id": "a", "type": "text", "text": "", "x": 0, "y": 0, "width": 9, "height": 9},
                {"id": "a", "type": "text", "text": "", "x": 0, "y": 0, "width": 9, "height": 9},
            ],
            "edges": [{"id": "e", "fromNode": "a", "toNode": "fantasma"}],
        }
    )
    with pytest.raises(CanvasImportError) as info:
        from_json_canvas(doc, "u")
    locs = [e["loc"] for e in info.value.errors]
    assert ["body", "nodes", 1, "id"] in locs and ["body", "edges", 0, "toNode"] in locs


def test_negociacion_de_contenido():
    assert negotiate(None) == MEDIA_TYPE
    assert negotiate("*/*") == MEDIA_TYPE
    assert negotiate("application/json") == "application/json"
    assert negotiate("application/json, */*;q=0.1") == "application/json"
    assert negotiate(f"application/json;q=0.5, {MEDIA_TYPE}") == MEDIA_TYPE
    assert negotiate("text/html,application/xhtml+xml,*/*;q=0.8") == MEDIA_TYPE
    assert negotiate("text/html") is None
    assert negotiate("application/json;q=0") is None


# ------------------------------------------------------------------ endpoints


@pytest.fixture
def team(client, ana, beto, caro, board):
    """Tablero de Ana: Beto es editor y Caro es viewer."""
    join(client, beto, invite(client, ana, board["id"], "editor")["token"])
    join(client, caro, invite(client, ana, board["id"], "viewer")["token"])
    return board


def export(client, board_id, headers, **params):
    return client.get(f"/boards/{board_id}/export", headers=headers, params=params)


def import_(client, board_id, headers, document, content_type=MEDIA_TYPE):
    return client.post(
        f"/boards/{board_id}/import",
        content=json.dumps(document),
        headers={**headers, "Content-Type": content_type},
    )


def test_exportar_descarga_un_archivo_canvas(client, team, caro):
    save(team["id"], NATIVE)
    r = export(client, team["id"], caro)  # viewer: canvas:view
    assert r.status_code == 200
    assert r.headers["content-type"] == MEDIA_TYPE
    assert r.headers["content-disposition"] == f'attachment; filename="board-{team["id"]}.canvas"'
    assert "jsoncanvas.org/spec/1.0" in r.headers["link"]
    assert r.json() == to_json_canvas(NATIVE)

    plain = export(client, team["id"], {**caro, "Accept": "application/json"})
    assert plain.headers["content-type"] == "application/json"
    assert export(client, team["id"], {**caro, "Accept": "text/html"}).status_code == 406
    assert "collaboard" not in export(client, team["id"], caro, extensions="false").text
    assert export(client, team["id"], caro, format="svg").status_code == 422


def test_rbac_de_s5_en_exportar_e_importar(client, team, ana, beto, caro):
    doc = to_json_canvas(NATIVE)
    assert export(client, team["id"], auth("dani")).status_code == 404  # no miembro
    assert export(client, team["id"], {}).status_code == 401
    assert import_(client, team["id"], caro, doc).status_code == 403  # viewer no importa
    assert import_(client, team["id"], auth("dani"), doc).status_code == 404
    assert import_(client, team["id"], {}, doc).status_code == 401
    assert import_(client, team["id"], beto, doc).status_code == 200  # editor
    assert import_(client, team["id"], ana, doc).status_code == 200  # owner


def test_importar_reemplaza_el_tablero_y_deja_historial(client, team, beto):
    save(team["id"], [element("viejo", "rectangle")])
    doc = to_json_canvas(NATIVE)
    r = import_(client, team["id"], beto, doc)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["nodes"], body["edges"], body["elements"]) == (7, 1, 8)
    assert body["version"]["name"] == "Importado desde JSON Canvas"
    assert body["backup"]["name"] == "Antes de importar JSON Canvas"

    with SessionLocal() as db:
        elements, seq = load_state(db, team["id"])
        names = [v.name for v in list_versions(db, team["id"])]
    assert [e["id"] for e in elements] == [e["id"] for e in NATIVE]
    assert all(e["authorId"] == "beto" for e in elements)
    assert seq == body["seq"]
    assert names[:2] == ["Importado desde JSON Canvas", "Antes de importar JSON Canvas"]
    assert export(client, team["id"], beto).json() == doc  # ida y vuelta por HTTP


def test_importar_avisa_a_quien_esta_conectado(client, team, beto):
    with client.websocket_connect(ws_url(team["id"], "ana")) as ws:
        assert until(ws, "sync")["elements"] == []
        import_(client, team["id"], beto, to_json_canvas(NATIVE))
        assert [e["id"] for e in until(ws, "sync")["elements"]] == [e["id"] for e in NATIVE]
        assert until(ws, "saved")["seq"] >= 1


def test_importar_rechaza_tipo_y_documento_invalidos(client, team, beto):
    doc = to_json_canvas(NATIVE)
    assert import_(client, team["id"], beto, doc, "text/plain").status_code == 415
    assert import_(client, team["id"], beto, doc, "application/json").status_code == 200
    bad = {"nodes": [{"id": "a", "type": "text", "x": 0, "y": 0, "width": 1, "height": 1}]}
    r = import_(client, team["id"], beto, bad)
    assert r.status_code == 422 and r.json()["detail"][0]["loc"][-1] == "text"
    broken = {"edges": [{"id": "e", "fromNode": "x", "toNode": "y"}]}
    assert import_(client, team["id"], beto, broken).status_code == 422
    with SessionLocal() as db:  # nada de lo rechazado llegó a CanvasDB
        assert [e["id"] for e in load_state(db, team["id"])[0]] == [e["id"] for e in NATIVE]


def test_contrato_openapi_31_publico(client):
    r = client.get("/interop/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    assert spec["openapi"].startswith("3.1")
    assert set(spec["paths"]) == {
        "/api/canvas/boards/{board_id}/export",
        "/api/canvas/boards/{board_id}/import",
    }
    body = spec["paths"]["/api/canvas/boards/{board_id}/import"]["post"]["requestBody"]
    assert set(body["content"]) == {MEDIA_TYPE, "application/json"}
    assert "JsonCanvasDocument" in spec["components"]["schemas"]
    assert "internal" not in json.dumps(spec["paths"])


def test_r4_pdp_caido_exportar_degrada_e_importar_falla_cerrado(monkeypatch):
    """Con el Circuit Breaker de R4: si el PDP cae, exportar (canvas:view) sigue en modo
    degradado de solo lectura y importar (canvas:edit) responde 503 sin tocar el tablero."""
    import time

    import httpx
    from fastapi.testclient import TestClient

    from app import internal_client, permissions
    from app.main import app

    internal_client.invalidate_access_cache()
    internal_client.reset_circuit_breaker()
    monkeypatch.setattr(internal_client, "AUTHZ_CACHE_TTL_SECONDS", 0.15)
    monkeypatch.setattr(internal_client, "CB_HTTP_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(internal_client, "CB_STALE_READONLY_TTL_SECONDS", 10.0)
    monkeypatch.setattr(permissions, "get_role_remote", permissions._DEFAULT_GET_ROLE_REMOTE)
    pdp_up = True

    def handler(request: httpx.Request) -> httpx.Response:
        if not pdp_up:
            return httpx.Response(503, json={"detail": "PDP caído"})
        return httpx.Response(
            200,
            json={
                "board_id": "b-i1-r4",
                "user_id": "ana",
                "role": "owner",
                "exists": True,
                "allowed": True,
                "permissions": ["canvas:view", "canvas:edit"],
                "cache_ttl_seconds": 1,
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(internal_client, "get_http_client", lambda: mock_client)
    document = {
        "nodes": [
            {"id": "n1", "type": "text", "x": 0, "y": 0, "width": 50, "height": 50, "text": "fuera"}
        ],
        "edges": [],
    }
    try:
        with TestClient(app) as c:
            headers = auth("ana", "Ana")
            assert c.get("/boards/b-i1-r4/export", headers=headers).status_code == 200

            pdp_up = False
            time.sleep(0.2)  # vence la caché fresca; queda la decisión stale de solo lectura

            exported = c.get("/boards/b-i1-r4/export", headers=headers)
            assert exported.status_code == 200
            assert exported.headers.get("X-Authz-Degraded") == "true"

            imported = c.post(
                "/boards/b-i1-r4/import",
                content=json.dumps(document),
                headers={**headers, "Content-Type": MEDIA_TYPE},
            )
            assert imported.status_code == 503
            assert imported.headers.get("Retry-After") == "5"
            with SessionLocal() as db:
                assert load_state(db, "b-i1-r4") == ([], 0)
    finally:
        internal_client.invalidate_access_cache()
        internal_client.reset_circuit_breaker()

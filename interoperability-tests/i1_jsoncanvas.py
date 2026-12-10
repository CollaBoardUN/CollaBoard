#!/usr/bin/env python3
"""Escenario I1 · Interoperabilidad: estándar abierto JSON Canvas 1.0 + contrato OpenAPI 3.1.

    # En proceso (sin Docker): collaboration-api (PDP) y pizarra-api reales, en memoria
    python interoperability-tests/i1_jsoncanvas.py --evidence docs/p4/evidencia/I1/despues

    # Contra el stack desplegado (HTTPS: reverse-proxy -> gateway -> pizarra-api)
    python interoperability-tests/i1_jsoncanvas.py --mode live --base https://localhost:8443 \
        --ca gateway/certs/ca.crt --evidence docs/p4/evidencia/I1/live

    # Solo la configuración (rutas del gateway y del servicio), sin ejecutar nada
    python interoperability-tests/i1_jsoncanvas.py --check-config-only

    # Línea base: el mismo script contra el código del P3 (sin adaptador)
    python interoperability-tests/i1_jsoncanvas.py --repo-root <copia del P3> \
        --evidence docs/p4/evidencia/I1/antes

Comprobaciones (cada una imprime OK o FAIL con su medida):
  I1-01  Configuración: rutas export/import y contrato publicados en el gateway; router montado.
  I1-02  Contrato OpenAPI 3.1 en /api/canvas/openapi.json: versión, rutas, tipos de contenido,
         esquema JsonCanvasDocument y esquemas válidos (JSON Schema 2020-12).
  I1-03  Exportar: 200, Content-Type application/vnd.jsoncanvas+json, archivo board-<id>.canvas.
  I1-04  Conformidad: el documento exportado cumple el esquema JSON Canvas 1.0 independiente
         (schemas/jsoncanvas-1.0.schema.json), con ids únicos y aristas a nodos existentes.
  I1-05  Correspondencia: cada elemento del tablero es un nodo o una arista, con su texto y color.
  I1-06  Negociación de contenido: Accept JSON -> application/json; Accept HTML -> 406;
         sin extensión -> estándar puro y válido.
  I1-07  Ida y vuelta: exportar -> importar en otro tablero -> exportar da el MISMO documento.
  I1-08  Archivo de otra herramienta (fixtures/externo-obsidian.canvas): se importa y al
         reexportar conserva nodos (posición, tamaño, texto) y aristas (origen, destino, etiqueta).
  I1-09  Estado e historial: el tablero quedó con lo importado y con la versión
         "Importado desde JSON Canvas".
  I1-10  RBAC de S5: viewer exporta (200) pero no importa (403); no miembro 404; sin token 401.
  I1-11  Robustez: documentos inválidos -> 422 y Content-Type ajeno -> 415, sin tocar el tablero.
  I1-12  Tiempo de la ida y vuelta completa (exportar + importar + exportar), mediana < 100 ms
         (1 corrida de calentamiento sin contar + 15 medidas). Como referencia del entorno se
         mide en el mismo momento GET /state, un endpoint que ya existía en el P3.

Termina con código 0 solo si todas pasan.
"""

from __future__ import annotations

import argparse
import copy
import importlib
import json
import logging
import os
import pathlib
import ssl
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "schemas" / "jsoncanvas-1.0.schema.json"
FIXTURE_PATH = HERE / "fixtures" / "externo-obsidian.canvas"
MEDIA_TYPE = "application/vnd.jsoncanvas+json"
JWT_SECRET_TEST = "secreto-de-pruebas-i1-interop-con-mas-de-32-bytes!!"
SERVICE_TOKEN_TEST = "token-interno-i1-interop-32-bytes!"
ROUNDTRIP_WARMUP = 1
ROUNDTRIP_RUNS = 15
ROUNDTRIP_LIMIT_MS = 100.0

LINES: list[str] = []
RESULTS: list[dict[str, Any]] = []


def emit(line: str = "") -> None:
    print(line, flush=True)
    LINES.append(line)


def report(check_id: str, ok: bool, name: str, detail: str = "", **measures: Any) -> bool:
    emit(f"{'OK  ' if ok else 'FAIL'} {check_id} {name}" + (f" — {detail}" if detail else ""))
    RESULTS.append({"id": check_id, "ok": ok, "name": name, "detail": detail, "measures": measures})
    return ok


def canonical(document: Any) -> str:
    return json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# El tablero de prueba: todos los tipos de figura de la Pizarra, decimales, colores, textos
# y un conector (la flecha va del lado derecho del rectángulo al lado izquierdo de la nota).
def board_elements() -> list[dict[str, Any]]:
    def el(eid: str, kind: str, **extra: Any) -> dict[str, Any]:
        base = {
            "id": eid,
            "type": kind,
            "x": 10,
            "y": 20,
            "width": 100,
            "height": 60,
            "fillColor": "transparent",
            "strokeColor": "#1F5FD6",
            "strokeWidth": 2,
        }
        base.update(extra)
        return base

    return [
        el("i1-rect", "rectangle", x=100.25, y=120.5, width=200, height=80, text="Hola"),
        el(
            "i1-nota",
            "sticky",
            x=400,
            y=100,
            width=150,
            height=150,
            fillColor="#FEF08A",
            text="Nota adhesiva",
        ),
        el("i1-circulo", "circle", x=50, y=300, width=80, height=40),
        el("i1-triangulo", "triangle", x=200, y=300, width=60, height=60, strokeColor="#D62828"),
        el("i1-estrella", "star", x=300, y=300, width=70, height=70, text="★"),
        el("i1-lapiz", "pencil", x=5.5, y=6.5, width=0, height=0, points=[0, 0, 10, 4, 20, -3]),
        el("i1-linea", "line", x=600, y=50, width=-40, height=90, points=[0, 0, -40, 90]),
        el(
            "i1-flecha",
            "arrow",
            x=300,
            y=161,
            width=100,
            height=14,
            points=[0, 0, 100, 14],
            text="conecta",
        ),
    ]


# ------------------------------------------------------------------ clientes


class Reply:
    """Respuesta HTTP mínima, igual para TestClient y httpx."""

    def __init__(self, status: int, headers: dict[str, str], text: str, ms: float):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.text = text
        self.ms = ms

    def json(self) -> Any:
        return json.loads(self.text)


def _purge_app_modules() -> None:
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            sys.modules.pop(name, None)


def _snapshot_app_modules() -> dict[str, Any]:
    return {k: v for k, v in sys.modules.items() if k == "app" or k.startswith("app.")}


class InProcessApi:
    """collaboration-api (PDP) y pizarra-api (PEP) reales, conectados en memoria (como S5)."""

    mode = "inprocess"

    def __init__(self, repo_root: pathlib.Path):
        import httpx
        import jwt
        from fastapi.testclient import TestClient

        self._jwt = jwt
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="i1_interop_"))
        os.environ.update(
            {
                "JWT_SECRET": JWT_SECRET_TEST,
                "JWT_ISSUER": "collaboard-auth",
                "AUTH_DEV_MODE": "false",
                "FRONTEND_URL": "https://localhost:8443",
                "ALLOWED_ORIGINS": "https://localhost:8443",
                "INTERNAL_SERVICE_TOKEN": SERVICE_TOKEN_TEST,
                "OUTBOX_ENABLED": "false",
                "LEGACY_BOARDS_ROUTES_ENABLED": "false",
                "COLABORACION_SERVICE_URL": "http://collaboration-api:8000",
            }
        )

        # 1. collaboration-api: PDP y dueño de tableros, miembros e invitaciones
        os.environ["BOARD_DATABASE_URL"] = f"sqlite:///{tmp / 'board.sqlite'}"
        os.environ["DATABASE_URL"] = os.environ["BOARD_DATABASE_URL"]
        _purge_app_modules()
        sys.path.insert(0, str(repo_root / "colaboracion-module"))
        try:
            db = importlib.import_module("app.database")
            main = importlib.import_module("app.main")
            db.Base.metadata.create_all(bind=db.engine)
            self.collab = TestClient(main.app)
            self._collab_modules = _snapshot_app_modules()
        finally:
            sys.path.pop(0)

        # 2. pizarra-api: CanvasDB solo con sus tablas (desacoplada de BoardDB)
        os.environ["CANVAS_DATABASE_URL"] = f"sqlite:///{tmp / 'canvas.sqlite'}"
        os.environ["DATABASE_URL"] = os.environ["CANVAS_DATABASE_URL"]
        _purge_app_modules()
        sys.path.insert(0, str(repo_root / "pizarra-module" / "pizarra-backend"))
        try:
            db = importlib.import_module("app.database")
            main = importlib.import_module("app.main")
            client_module = importlib.import_module("app.internal_client")
            models = importlib.import_module("app.persistence.models")
            for table in (models.BoardState, models.BoardVersion, models.PurgedBoard):
                table.__table__.create(bind=db.engine, checkfirst=True)
        finally:
            sys.path.pop(0)

        collab = self.collab

        def to_pdp(request: httpx.Request) -> httpx.Response:
            r = collab.request(
                request.method,
                request.url.raw_path.decode(),
                headers=dict(request.headers),
                content=request.content,
            )
            return httpx.Response(r.status_code, headers=dict(r.headers), content=r.content)

        pdp = httpx.AsyncClient(
            transport=httpx.MockTransport(to_pdp), base_url="http://collaboration-api:8000"
        )
        client_module.get_http_client = lambda: pdp
        self.pizarra = TestClient(main.app, raise_server_exceptions=False)
        logging.getLogger("collaboard").setLevel(logging.WARNING)  # salida limpia: solo OK/FAIL

    def new_user(self, key: str, name: str) -> str:
        now = datetime.now(UTC)
        return self._jwt.encode(
            {
                "sub": f"u-{key}",
                "name": name,
                "iss": "collaboard-auth",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=30)).timestamp()),
            },
            JWT_SECRET_TEST,
            algorithm="HS256",
        )

    def _route(self, path: str):
        if path.startswith("/api/canvas/openapi.json"):
            return self.pizarra, "/interop/openapi.json"
        if path.startswith("/api/canvas/"):
            return self.pizarra, path.removeprefix("/api/canvas")
        return self.collab, path.removeprefix("/api")

    def request(self, method: str, path: str, token: str | None = None, **kw: Any) -> Reply:
        client, internal = self._route(path)
        headers = dict(kw.pop("headers", None) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        t0 = time.perf_counter()
        r = client.request(method, internal, headers=headers, **kw)
        return Reply(r.status_code, dict(r.headers), r.text, (time.perf_counter() - t0) * 1000)

    def draw(self, board_id: str, token: str, elements: list[dict]) -> None:
        with self.pizarra.websocket_connect(f"/ws/boards/{board_id}?token={token}") as ws:
            _draw(ws.receive_json, ws.send_json, elements)


class LiveApi:
    """El stack desplegado, por HTTPS a través de reverse-proxy y gateway."""

    mode = "live"

    def __init__(self, base: str, ca: str | None):
        import httpx

        self.base = base.rstrip("/")
        self.ssl = ssl.create_default_context(cafile=ca) if ca else None
        verify: Any = self.ssl if self.ssl else True
        self.http = httpx.Client(base_url=self.base, verify=verify, timeout=15.0)
        self._run = int(time.time())

    def new_user(self, key: str, name: str) -> str:
        r = self.http.post(
            "/api/auth/register",
            json={
                "name": name,
                "email": f"i1.{key}.{self._run}@example.com",
                "password": "Interop-JsonCanvas-2026!",
                "confirm_password": "Interop-JsonCanvas-2026!",
            },
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"registro de {key}: HTTP {r.status_code} {r.text[:200]}")
        return r.json()["access_token"]

    def request(self, method: str, path: str, token: str | None = None, **kw: Any) -> Reply:
        headers = dict(kw.pop("headers", None) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        t0 = time.perf_counter()
        r = self.http.request(method, path, headers=headers, **kw)
        return Reply(r.status_code, dict(r.headers), r.text, (time.perf_counter() - t0) * 1000)

    def draw(self, board_id: str, token: str, elements: list[dict]) -> None:
        from websockets.sync.client import connect

        url = self.base.replace("https://", "wss://").replace("http://", "ws://")
        with connect(
            f"{url}/ws/boards/{board_id}",
            additional_headers={"Authorization": f"Bearer {token}"},
            origin=self.base,
            ssl=self.ssl if url.startswith("wss://") else None,
            open_timeout=10,
        ) as ws:
            _draw(
                lambda: json.loads(ws.recv(timeout=10)), lambda m: ws.send(json.dumps(m)), elements
            )


def _draw(receive, send, elements: list[dict]) -> None:
    """Dibuja con el mismo protocolo del navegador: espera `sync`, manda `ops` y espera `ack`."""
    for _ in range(30):
        if receive().get("type") == "sync":
            break
    send({"type": "ops", "ref": 1, "ops": [{"op": "add", "element": e} for e in elements]})
    for _ in range(30):
        message = receive()
        if message.get("type") == "ack":
            return
        if message.get("type") == "error":
            raise RuntimeError(f"la Pizarra rechazó el dibujo: {message}")
    raise RuntimeError("la Pizarra no confirmó el dibujo (sin ack)")


# ------------------------------------------------------------------ utilidades de escenario


def create_board(api, owner: str, name: str) -> str:
    r = api.request("POST", "/api/boards", owner, json={"name": name})
    if r.status_code != 201:
        raise RuntimeError(f"crear tablero: HTTP {r.status_code} {r.text[:200]}")
    return r.json()["id"]


def add_member(api, board_id: str, owner: str, member: str, role: str) -> None:
    r = api.request("POST", f"/api/boards/{board_id}/invite", owner, json={"role": role})
    token = r.json()["token"]
    r = api.request("POST", f"/api/invites/{token}/accept", member)
    if r.status_code != 200:
        raise RuntimeError(f"aceptar invitación ({role}): HTTP {r.status_code}")


def export(api, board_id: str, token: str | None, accept: str | None = None, **params) -> Reply:
    headers = {"Accept": accept} if accept else {}
    return api.request(
        "GET",
        f"/api/canvas/boards/{board_id}/export",
        token,
        headers=headers,
        params={"format": "jsoncanvas", **params},
    )


def import_(api, board_id: str, token: str | None, body: Any, content_type: str = MEDIA_TYPE):
    data = body if isinstance(body, str) else json.dumps(body)
    return api.request(
        "POST",
        f"/api/canvas/boards/{board_id}/import",
        token,
        headers={"Content-Type": content_type},
        content=data.encode(),
    )


def conformance_errors(document: Any) -> list[str]:
    """Errores contra el esquema JSON Canvas 1.0 independiente + reglas que no expresa."""
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = [
        f"{'/'.join(str(p) for p in e.absolute_path) or '(raíz)'}: {e.message}"
        for e in Draft202012Validator(schema).iter_errors(document)
    ]
    if errors or not isinstance(document, dict):
        return errors
    nodes, edges = document.get("nodes", []), document.get("edges", [])
    ids = [n["id"] for n in nodes] + [e["id"] for e in edges]
    errors += [f"id repetido: {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    node_ids = {n["id"] for n in nodes}
    for edge in edges:
        for end in ("fromNode", "toNode"):
            if edge[end] not in node_ids:
                errors.append(f"arista {edge['id']}: {end} '{edge[end]}' no existe")
    return errors


def element_color(element: dict) -> str | None:
    def hex6(v: Any) -> bool:
        return isinstance(v, str) and len(v) == 7 and v.startswith("#")

    if element["type"] == "sticky":
        return element.get("fillColor") if hex6(element.get("fillColor")) else None
    if hex6(element.get("strokeColor")):
        return element["strokeColor"]
    return element.get("fillColor") if hex6(element.get("fillColor")) else None


# ------------------------------------------------------------------ comprobaciones


def check_config(repo_root: pathlib.Path) -> bool:
    def read(rel: str) -> str:
        path = repo_root / rel
        return path.read_text(encoding="utf-8") if path.exists() else ""

    routes = read("gateway/templates/snippets/api-routes.conf.template")
    hardening = read("gateway/templates/10-hardening.conf.template")
    main_py = read("pizarra-module/pizarra-backend/app/main.py")
    found = {
        "gateway_export_import": "state|export|import|versions" in routes,
        "gateway_contrato": "location = /api/canvas/openapi.json" in routes
        and "/interop/openapi.json" in routes,
        "gateway_allow_405": "/api/canvas/openapi" in hardening,
        "adaptador": (
            repo_root / "pizarra-module/pizarra-backend/app/adapters/json_canvas.py"
        ).exists(),
        "router_montado": "interoperability.router" in main_py
        and "interoperability.contract_router" in main_py,
    }
    missing = [k for k, v in found.items() if not v]
    return report(
        "I1-01",
        not missing,
        "Configuración: rutas JSON Canvas y contrato en gateway, adaptador y router en pizarra-api",
        "todo presente" if not missing else f"falta: {', '.join(missing)}",
        **found,
    )


def check_contract(api) -> dict | None:
    r = api.request("GET", "/api/canvas/openapi.json")
    if r.status_code != 200:
        report("I1-02", False, "Contrato OpenAPI 3.1 publicado", f"HTTP {r.status_code}")
        return None
    spec = r.json()
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError

    problems: list[str] = []
    if not str(spec.get("openapi", "")).startswith("3.1"):
        problems.append(f"openapi={spec.get('openapi')}")
    paths = spec.get("paths", {})
    export_op = paths.get("/api/canvas/boards/{board_id}/export", {}).get("get")
    import_op = paths.get("/api/canvas/boards/{board_id}/import", {}).get("post")
    if not export_op or not import_op:
        problems.append("faltan las rutas export/import")
    else:
        if set(export_op["responses"]["200"].get("content", {})) != {
            MEDIA_TYPE,
            "application/json",
        }:
            problems.append("export no declara los dos tipos de respuesta")
        if set(import_op.get("requestBody", {}).get("content", {})) != {
            MEDIA_TYPE,
            "application/json",
        }:
            problems.append("import no declara los dos tipos de cuerpo")
        for code in ("401", "403", "404", "415", "422"):
            if code not in import_op["responses"]:
                problems.append(f"import sin respuesta {code}")
    if any("internal" in p for p in paths):
        problems.append("publica rutas internas")
    schemas = spec.get("components", {}).get("schemas", {})
    if "JsonCanvasDocument" not in schemas:
        problems.append("sin esquema JsonCanvasDocument")
    for name, schema in schemas.items():
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            problems.append(f"esquema {name} inválido: {exc.message}")
    validator = "estructural + JSON Schema 2020-12"
    try:  # validación oficial completa si la herramienta está instalada
        from openapi_spec_validator import validate

        validate(spec)
        validator = "openapi-spec-validator"
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 - se reporta el motivo exacto
        problems.append(f"openapi-spec-validator: {exc}")
    report(
        "I1-02",
        not problems,
        "Contrato OpenAPI 3.1 publicado en /api/canvas/openapi.json",
        f"openapi={spec.get('openapi')}, rutas={len(paths)}, esquemas={len(schemas)}, "
        f"validación={validator}" + (f"; problemas: {problems}" if problems else ""),
        openapi=spec.get("openapi"),
        paths=sorted(paths),
        schemas=len(schemas),
        validator=validator,
        problems=problems,
    )
    return spec


def run_suite(api, repo_root: pathlib.Path) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    check_config(repo_root)
    artifacts["contrato"] = check_contract(api)

    users = {
        key: api.new_user(key, name)
        for key, name in (
            ("owner", "Ana Owner"),
            ("editor", "Beto Editor"),
            ("viewer", "Caro Viewer"),
            ("outsider", "Dani Externa"),
        )
    }
    elements = board_elements()
    board_a = create_board(api, users["owner"], "I1 · tablero original")
    add_member(api, board_a, users["owner"], users["editor"], "editor")
    add_member(api, board_a, users["owner"], users["viewer"], "viewer")
    api.draw(board_a, users["owner"], elements)
    board_b = create_board(api, users["owner"], "I1 · destino de la ida y vuelta")
    board_c = create_board(api, users["owner"], "I1 · importado de otra herramienta")
    emit(f"     tableros: original={board_a} destino={board_b} externo={board_c}")

    # I1-03 Exportar
    r = export(api, board_a, users["owner"])
    first = r.json() if r.status_code == 200 else None
    disposition = r.headers.get("content-disposition", "")
    ok = (
        r.status_code == 200
        and r.headers.get("content-type", "").startswith(MEDIA_TYPE)
        and disposition == f'attachment; filename="board-{board_a}.canvas"'
    )
    report(
        "I1-03",
        ok,
        "Exportar el tablero como archivo .canvas",
        f"HTTP {r.status_code}, Content-Type={r.headers.get('content-type')}, "
        f"Content-Disposition={disposition or '-'}, {r.ms:.1f} ms",
        status=r.status_code,
        ms=round(r.ms, 2),
    )
    artifacts["exportado"] = first
    if first is None:
        for check_id, name in (
            ("I1-04", "Conformidad con JSON Canvas 1.0"),
            ("I1-05", "Correspondencia elemento a elemento"),
            ("I1-06", "Negociación de contenido"),
            ("I1-07", "Ida y vuelta exportar -> importar -> exportar"),
            ("I1-08", "Importar un archivo de otra herramienta"),
            ("I1-09", "Estado e historial tras importar"),
            ("I1-10", "RBAC de S5 en exportar e importar"),
            ("I1-11", "Rechazo de documentos inválidos"),
            ("I1-12", "Tiempo de la ida y vuelta"),
        ):
            report(check_id, False, name, "no hay endpoint de exportación (sin interoperabilidad)")
        return artifacts

    # I1-04 Conformidad
    errors = conformance_errors(first)
    total = len(first.get("nodes", [])) + len(first.get("edges", []))
    report(
        "I1-04",
        not errors,
        "Conformidad con el esquema JSON Canvas 1.0 (oráculo independiente)",
        f"{total - min(len(errors), total)}/{total} objetos conformes, {len(errors)} errores"
        + (f": {errors[:3]}" if errors else ""),
        objects=total,
        errors=errors,
        conformance_pct=round(100.0 * (total - min(len(errors), total)) / total, 1) if total else 0,
    )

    # I1-05 Correspondencia con el estado interno
    state = api.request("GET", f"/api/canvas/boards/{board_a}/state", users["owner"]).json()
    internal = {e["id"]: e for e in state["elements"]}
    nodes = {n["id"]: n for n in first["nodes"]}
    edges = {e["id"]: e for e in first["edges"]}
    mismatches: list[str] = []
    if set(internal) != set(nodes) | set(edges):
        mismatches.append(
            f"ids: tablero={sorted(internal)} documento={sorted(nodes) + sorted(edges)}"
        )
    for eid, element in internal.items():
        text = element.get("text") or ""
        if eid in nodes:
            node = nodes[eid]
            if node["text"] != text:
                mismatches.append(f"{eid}: texto")
            if node.get("color") != element_color(element):
                mismatches.append(f"{eid}: color")
            ext = (node.get("collaboard") or {}).get("element", {})
            if ext != {k: v for k, v in element.items() if k != "authorId"}:
                mismatches.append(f"{eid}: geometría exacta en la extensión")
        elif eid in edges:
            edge = edges[eid]
            if (edge.get("label") or "") != text or edge.get("color") != element.get("strokeColor"):
                mismatches.append(f"{eid}: etiqueta o color de la arista")
    report(
        "I1-05",
        not mismatches,
        "Correspondencia: cada elemento es un nodo o una arista con su texto, color y geometría",
        f"{len(internal)} elementos -> {len(nodes)} nodos + {len(edges)} aristas"
        + (f"; diferencias: {mismatches}" if mismatches else ""),
        elements=len(internal),
        nodes=len(nodes),
        edges=len(edges),
        mismatches=mismatches,
    )

    # I1-06 Negociación de contenido
    as_json = export(api, board_a, users["owner"], accept="application/json")
    as_html = export(api, board_a, users["owner"], accept="text/html")
    pure = export(api, board_a, users["owner"], extensions="false")
    pure_doc = pure.json() if pure.status_code == 200 else {}
    ok = (
        as_json.status_code == 200
        and as_json.headers.get("content-type", "").startswith("application/json")
        and as_html.status_code == 406
        and pure.status_code == 200
        and "collaboard" not in pure.text
        and not conformance_errors(pure_doc)
    )
    report(
        "I1-06",
        ok,
        "Negociación de contenido y modo estándar puro",
        f"Accept JSON -> {as_json.status_code} {as_json.headers.get('content-type')}; "
        f"Accept HTML -> {as_html.status_code}; extensions=false -> {pure.status_code}, "
        f"sin extensión={'collaboard' not in pure.text}",
    )
    artifacts["estandar_puro"] = pure_doc

    # I1-07 Ida y vuelta
    r_import = import_(api, board_b, users["owner"], first)
    second_reply = export(api, board_b, users["owner"])
    second = second_reply.json() if second_reply.status_code == 200 else None
    same = second is not None and canonical(second) == canonical(first)
    report(
        "I1-07",
        r_import.status_code == 200 and same,
        "Ida y vuelta: exportar -> importar en otro tablero -> exportar da el mismo documento",
        f"import HTTP {r_import.status_code}; documentos idénticos={same} "
        f"({len(first['nodes'])} nodos, {len(first['edges'])} aristas: 100 % de posiciones, "
        "tamaños, colores y textos)"
        if same
        else f"import HTTP {r_import.status_code}; difieren",
        identical=same,
        nodes=len(first["nodes"]),
        edges=len(first["edges"]),
    )

    # I1-08 Archivo de otra herramienta
    external = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    r_ext = import_(api, board_c, users["owner"], FIXTURE_PATH.read_text(encoding="utf-8"))
    reexported_reply = export(api, board_c, users["owner"])
    reexported = reexported_reply.json() if reexported_reply.status_code == 200 else {}
    out_nodes = {n["id"]: n for n in reexported.get("nodes", [])}
    out_edges = {e["id"]: e for e in reexported.get("edges", [])}
    lost: list[str] = []
    for node in external["nodes"]:
        out = out_nodes.get(node["id"])
        expected_text = (
            node.get("text")
            or node.get("label")
            or node.get("url")
            or (node.get("file", "") + node.get("subpath", ""))
        )
        if out is None:
            lost.append(f"nodo {node['id']}")
        elif (out["x"], out["y"], out["width"], out["height"]) != (
            node["x"],
            node["y"],
            node["width"],
            node["height"],
        ) or out["text"] != expected_text:
            lost.append(f"nodo {node['id']} cambió")
    for edge in external["edges"]:
        out = out_edges.get(edge["id"])
        if out is None:
            lost.append(f"arista {edge['id']}")
        elif (out["fromNode"], out["toNode"], out.get("label")) != (
            edge["fromNode"],
            edge["toNode"],
            edge.get("label"),
        ):
            lost.append(f"arista {edge['id']} cambió")
    body = r_ext.json() if r_ext.status_code == 200 else {}
    ok = r_ext.status_code == 200 and not lost and not conformance_errors(reexported)
    report(
        "I1-08",
        ok,
        "Archivo de otra herramienta (Obsidian Canvas): importar y reexportar sin pérdida",
        f"import HTTP {r_ext.status_code} ({body.get('nodes')} nodos, {body.get('edges')} aristas "
        f"-> {body.get('elements')} elementos); reexportado: {len(out_nodes)} nodos, "
        f"{len(out_edges)} aristas" + (f"; perdidos: {lost}" if lost else "; 0 pérdidas"),
        imported_status=r_ext.status_code,
        lost=lost,
    )
    artifacts["externo_reexportado"] = reexported

    # I1-09 Estado e historial
    state_b = api.request("GET", f"/api/canvas/boards/{board_b}/state", users["owner"])
    versions = api.request("GET", f"/api/canvas/boards/{board_b}/versions", users["owner"])
    names = [v.get("name") for v in versions.json()] if versions.status_code == 200 else []
    ids_b = [e["id"] for e in state_b.json()["elements"]] if state_b.status_code == 200 else []
    ok = ids_b == [e["id"] for e in state["elements"]] and "Importado desde JSON Canvas" in names
    report(
        "I1-09",
        ok,
        "Estado e historial: el tablero destino quedó con lo importado y su versión",
        f"{len(ids_b)} elementos en CanvasDB; versiones={names[:3]}",
        versions=names,
    )

    # I1-10 RBAC (S5): exportar = canvas:view; importar = canvas:edit
    observed = {
        "viewer exporta": export(api, board_a, users["viewer"]).status_code,
        "viewer importa": import_(api, board_a, users["viewer"], first).status_code,
        "editor importa": import_(api, board_a, users["editor"], first).status_code,
        "no miembro exporta": export(api, board_a, users["outsider"]).status_code,
        "no miembro importa": import_(api, board_a, users["outsider"], first).status_code,
        "sin token exporta": export(api, board_a, None).status_code,
        "sin token importa": import_(api, board_a, None, first).status_code,
    }
    expected = {
        "viewer exporta": 200,
        "viewer importa": 403,
        "editor importa": 200,
        "no miembro exporta": 404,
        "no miembro importa": 404,
        "sin token exporta": 401,
        "sin token importa": 401,
    }
    report(
        "I1-10",
        observed == expected,
        "RBAC de S5 intacto: viewer exporta pero no importa; no miembro 404; sin token 401",
        ", ".join(f"{k}={v}" for k, v in observed.items()),
        observed=observed,
        expected=expected,
    )

    # I1-11 Robustez: lo inválido se rechaza y no toca el tablero
    before = canonical(export(api, board_a, users["owner"]).json())
    broken_ref = copy.deepcopy(first)
    broken_ref["edges"] = [{"id": "e-rota", "fromNode": "i1-rect", "toNode": "no-existe"}]
    duplicated = copy.deepcopy(first)
    duplicated["nodes"].append(copy.deepcopy(duplicated["nodes"][0]))
    decimal = copy.deepcopy(first)
    decimal["nodes"][0]["x"] = 10.5
    invalid = {
        "nodo text sin texto": {
            "nodes": [{"id": "a", "type": "text", "x": 0, "y": 0, "width": 9, "height": 9}]
        },
        "tipo de nodo desconocido": {
            "nodes": [{"id": "a", "type": "svg", "x": 0, "y": 0, "width": 9, "height": 9}]
        },
        "coordenada no entera": decimal,
        "color inválido": {
            "nodes": [
                {
                    "id": "a",
                    "type": "text",
                    "text": "",
                    "x": 0,
                    "y": 0,
                    "width": 9,
                    "height": 9,
                    "color": "rojo",
                }
            ]
        },
        "arista a nodo inexistente": broken_ref,
        "id repetido": duplicated,
        "JSON mal formado": '{"nodes": [',
    }
    observed = {
        name: import_(api, board_a, users["owner"], doc).status_code
        for name, doc in invalid.items()
    }
    observed["Content-Type text/plain"] = import_(
        api, board_a, users["owner"], first, "text/plain"
    ).status_code
    after = canonical(export(api, board_a, users["owner"]).json())
    ok = (
        all(v == 422 for k, v in observed.items() if k != "Content-Type text/plain")
        and observed["Content-Type text/plain"] == 415
        and before == after
    )
    report(
        "I1-11",
        ok,
        "Robustez: documentos inválidos -> 422, tipo ajeno -> 415, tablero intacto",
        ", ".join(f"{k}={v}" for k, v in observed.items()) + f"; tablero intacto={before == after}",
        observed=observed,
        unchanged=before == after,
    )

    # I1-12 Tiempo de la ida y vuelta completa, cada vez hacia un tablero nuevo (caso real:
    # abrir en CollaBoard un archivo que llega de fuera). Crear el tablero no se cronometra.
    # El gateway limita la API a 30 peticiones/s por IP (S2). Cada corrida hace 5 peticiones;
    # las pausas (fuera del cronómetro) mantienen al cliente por debajo del límite.
    pause = 2.0 if api.mode == "live" else 0.0
    time.sleep(pause)
    runs: list[float] = []
    reference: list[float] = []
    for run in range(ROUNDTRIP_WARMUP + ROUNDTRIP_RUNS):
        time.sleep(pause / 8)
        target = create_board(api, users["owner"], f"I1 · cronómetro {run + 1}")
        t0 = time.perf_counter()
        doc = export(api, board_a, users["owner"]).json()
        imported = import_(api, target, users["owner"], doc)
        again = export(api, target, users["owner"])
        elapsed = (time.perf_counter() - t0) * 1000
        if imported.status_code != 200 or canonical(again.json()) != canonical(doc):
            elapsed = float("inf")  # una ida y vuelta que no es fiel no cuenta como rápida
        state_ms = api.request("GET", f"/api/canvas/boards/{board_a}/state", users["owner"]).ms
        if run >= ROUNDTRIP_WARMUP:
            runs.append(elapsed)
            reference.append(state_ms)
    median = statistics.median(runs)
    reference_median = statistics.median(reference)
    report(
        "I1-12",
        median < ROUNDTRIP_LIMIT_MS,
        f"Ida y vuelta completa (exportar + importar + exportar) en < {ROUNDTRIP_LIMIT_MS:.0f} ms",
        f"mediana={median:.1f} ms, mín={min(runs):.1f} ms, máx={max(runs):.1f} ms "
        f"({ROUNDTRIP_RUNS} corridas, {total} objetos; referencia GET /state del P3: "
        f"mediana={reference_median:.1f} ms)",
        runs_ms=[round(v, 2) for v in runs],
        median_ms=round(median, 2),
        reference_state_median_ms=round(reference_median, 2),
    )
    return artifacts


# ------------------------------------------------------------------ evidencia


def write_evidence(
    directory: pathlib.Path, mode: str, repo_root: pathlib.Path, artifacts: dict[str, Any]
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    passed = sum(1 for r in RESULTS if r["ok"])
    summary = {
        "escenario": "I1 · Interoperabilidad (JSON Canvas 1.0 + OpenAPI 3.1)",
        "fecha_utc": datetime.now(UTC).isoformat(),
        "modo": mode,
        "repositorio": repo_root.name,
        "resultado": "OK" if passed == len(RESULTS) else "FAIL",
        "aprobadas": passed,
        "total": len(RESULTS),
        "comprobaciones": RESULTS,
    }
    (directory / "i1-resumen.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (directory / "i1-salida.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    rows = "\n".join(
        f"| `{r['id']}` | {r['name']} | `{'OK' if r['ok'] else 'FAIL'}` | {r['detail'] or '-'} |"
        for r in RESULTS
    )
    (directory / "i1-reporte.md").write_text(
        f"# Evidencia I1 — Interoperabilidad JSON Canvas 1.0 + OpenAPI 3.1\n\n"
        f"- **Fecha (UTC):** `{summary['fecha_utc']}`\n"
        f"- **Modo:** `{mode}` · **Código bajo prueba:** `{repo_root.name}`\n"
        f"- **Resultado global:** `{summary['resultado']}` ({passed}/{len(RESULTS)})\n\n"
        f"| ID | Comprobación | Resultado | Medida |\n|---|---|---|---|\n{rows}\n",
        encoding="utf-8",
    )
    files = {
        "ejemplo-exportado.canvas": artifacts.get("exportado"),
        "ejemplo-estandar-puro.canvas": artifacts.get("estandar_puro"),
        "externo-reexportado.canvas": artifacts.get("externo_reexportado"),
        "contrato-openapi.json": artifacts.get("contrato"),
    }
    for name, content in files.items():
        if content:
            (directory / name).write_text(
                json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    emit(f"\nEvidencia en {directory}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--mode", choices=("inprocess", "live"), default="inprocess")
    parser.add_argument("--base", default="https://localhost:8443", help="URL pública (live)")
    parser.add_argument(
        "--ca",
        default="gateway/certs/ca.crt",
        help='CA del certificado TLS (live); "" para el almacén del sistema',
    )
    parser.add_argument(
        "--repo-root", default=str(HERE.parent), help="Raíz del código bajo prueba (en proceso)"
    )
    parser.add_argument("--evidence", default=None, help="Carpeta donde guardar la evidencia")
    parser.add_argument("--check-config-only", action="store_true")
    args = parser.parse_args()
    repo_root = pathlib.Path(args.repo_root).resolve()

    emit("I1 · Interoperabilidad: JSON Canvas 1.0 + contrato OpenAPI 3.1")
    emit(f"     modo={'config' if args.check_config_only else args.mode} código={repo_root.name}\n")
    artifacts: dict[str, Any] = {}
    if args.check_config_only:
        check_config(repo_root)
    else:
        try:
            if args.mode == "live":
                api = LiveApi(args.base, args.ca or None)
            else:
                api = InProcessApi(repo_root)
            artifacts = run_suite(api, repo_root)
        except Exception as exc:  # noqa: BLE001 - el escenario se reporta como FAIL, no se cae
            report("I1-XX", False, "Ejecución del escenario", f"{type(exc).__name__}: {exc}")

    passed = sum(1 for r in RESULTS if r["ok"])
    emit(f"\nResultado: {passed}/{len(RESULTS)} comprobaciones OK")
    if args.evidence:
        write_evidence(pathlib.Path(args.evidence).resolve(), args.mode, repo_root, artifacts)
    return 0 if RESULTS and passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())

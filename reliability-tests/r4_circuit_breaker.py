"""Escenario R4 · Resiliencia PEP -> PDP (Circuit Breaker + Bulkhead + Timeout + Stale-While-Error).

    python reliability-tests/r4_circuit_breaker.py
    python reliability-tests/r4_circuit_breaker.py --evidence docs/p4/evidencia/R4/despues
    python reliability-tests/r4_circuit_breaker.py --target-root "<ruta-P3>" --evidence docs/p4/evidencia/R4/antes
    python reliability-tests/r4_circuit_breaker.py --mode http --base-url https://localhost:8443
    python reliability-tests/r4_circuit_breaker.py --check-config-only

Comprueba cuantitativamente las 10 propiedades del Escenario R4 en la comunicación síncrona
entre los Policy Enforcement Points (`pizarra-api` y `chat-api`) y el Policy Decision Point
(`collaboration-api`):

  R4-01  Configuración estática PEP->PDP (Timeout <= 1.0 s, CircuitBreaker, Bulkhead y Stale TTL
         tanto en `pizarra-backend` como en `chat-module`, `docker-compose.yml` y `.env.example`).
  R4-02  Telemetría interna protegida con `X-Service-Token` (`GET /internal/canvas/circuit-breaker`
         y `GET /internal/chat/circuit-breaker`).
  R4-03  No-Trip ante denegaciones legítimas `403`/`404` del PDP (preserva S5 sin abrir circuito).
  R4-04  Apertura del Circuit Breaker (`CLOSED -> OPEN`) tras `N = 3` fallos de infraestructura y
         absorción del `100 %` de llamadas subsecuentes (`0` peticiones HTTP al PDP caído).
  R4-05  Latencia *Fail-Fast* bajo PDP colgado/lento (`p95 < 10 ms` en `OPEN` frente al bloqueo
         acumulado de varios segundos sin interruptor).
  R4-06  Supervivencia de WebSockets colaborativos activos ante caída temporal del PDP
         (`0` falsas expulsiones `4403 "Ya no eres miembro"`).
  R4-07  Degradación elegante solo-lectura REST (`Stale-While-Error`: `GET /boards/{id}/state`
         responde `200 OK` con `X-Authz-Degraded: true`).
  R4-08  Seguridad *Fail-Closed* estricta durante la degradación: toda mutación (`POST /versions`,
         `ops` WS, `chat:send`) recibe `503`/`pdp_degraded` y usuarios no verificados reciben `503`/`1011`.
  R4-09  Bulkhead de concurrencia máxima (`CB_BULKHEAD_MAX_CONCURRENCY`) aísla llamadas simultáneas
         en vuelo hacia un PDP degradado.
  R4-10  Autorrecuperación automática (`OPEN -> HALF_OPEN -> CLOSED`) mediante sonda única tras
         `CB_RECOVERY_TIMEOUT_SECONDS`, restaurando permisos `editor` en el mismo WebSocket abierto.

Con `--evidence DIR` genera `r4-resumen.json`, `r4-metricas-latencia.json`, `r4-reporte.md` y `r4-salida.txt`.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import importlib
import json
import os
import pathlib
import re
import ssl
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

SCRIPT_ROOT = pathlib.Path(__file__).resolve().parent.parent
JWT_SECRET_TEST = "clave-pruebas-r4-circuit-breaker-con-mas-de-32-bytes-seguros"
SERVICE_TOKEN_TEST = "token-interno-pruebas-r4"

CHECKS: list[dict[str, Any]] = []
OUTPUT_LINES: list[str] = []


def emit(line: str = "") -> None:
    print(line)
    OUTPUT_LINES.append(line)


def record_check(code: str, ok: bool, title: str, detail: str, metrics: dict[str, Any] | None = None) -> None:
    tag = "OK  " if ok else "FAIL"
    msg = f"{tag} [{code}] {title}" + (f" — {detail}" if detail else "")
    emit(msg)
    CHECKS.append(
        {
            "code": code,
            "ok": bool(ok),
            "title": title,
            "detail": detail,
            "metrics": metrics or {},
        }
    )


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def inspect_static_config(repo_root: pathlib.Path) -> dict[str, Any]:
    """Inspecciona código y configuración de Pizarra PEP, Chat PEP y Docker Compose."""
    pizarra_cfg_path = repo_root / "pizarra-module" / "pizarra-backend" / "app" / "config.py"
    pizarra_ic_path = repo_root / "pizarra-module" / "pizarra-backend" / "app" / "internal_client.py"
    chat_yml_path = repo_root / "chat-module" / "src" / "main" / "resources" / "application.yml"
    chat_client_path = (
        repo_root
        / "chat-module"
        / "src"
        / "main"
        / "java"
        / "edu"
        / "collaboard"
        / "chat"
        / "service"
        / "CollaborationClient.java"
    )
    chat_internal_path = (
        repo_root
        / "chat-module"
        / "src"
        / "main"
        / "java"
        / "edu"
        / "collaboard"
        / "chat"
        / "api"
        / "InternalChatController.java"
    )
    compose_path = repo_root / "docker-compose.yml"

    pizarra_cfg = pizarra_cfg_path.read_text(encoding="utf-8") if pizarra_cfg_path.exists() else ""
    pizarra_ic = pizarra_ic_path.read_text(encoding="utf-8") if pizarra_ic_path.exists() else ""
    chat_yml = chat_yml_path.read_text(encoding="utf-8") if chat_yml_path.exists() else ""
    chat_client = chat_client_path.read_text(encoding="utf-8") if chat_client_path.exists() else ""
    chat_internal = chat_internal_path.read_text(encoding="utf-8") if chat_internal_path.exists() else ""
    compose_txt = compose_path.read_text(encoding="utf-8") if compose_path.exists() else ""

    # Extraer timeout en pizarra
    m_piz_to = re.search(r'CB_HTTP_TIMEOUT_SECONDS",\s*"([0-9.]+)"', pizarra_cfg)
    if m_piz_to:
        pizarra_timeout_s = float(m_piz_to.group(1))
    else:
        m_legacy = re.search(r"INTERNAL_TIMEOUT\s*=\s*([0-9.]+)", pizarra_ic)
        pizarra_timeout_s = float(m_legacy.group(1)) if m_legacy else 5.0

    # Extraer timeout en chat-api
    m_chat_to = re.search(r"COLLABORATION_TIMEOUT_MS:([0-9]+)", chat_yml)
    chat_timeout_ms = int(m_chat_to.group(1)) if m_chat_to else 4000

    pizarra_has_cb = "class CircuitBreaker" in pizarra_ic and "HALF_OPEN" in pizarra_ic
    pizarra_has_bulkhead = "CB_BULKHEAD_MAX_CONCURRENCY" in pizarra_ic
    pizarra_has_stale = "CB_STALE_READONLY_TTL_SECONDS" in pizarra_ic
    chat_has_cb = "enum CircuitState" in chat_client and "HALF_OPEN" in chat_client
    chat_has_bulkhead = "Semaphore" in chat_client and "cbBulkheadMax" in chat_client
    chat_has_stale = "cbStaleReadonlyTtlMs" in chat_client and "READONLY_CHAT_ACTIONS" in chat_client
    chat_has_telemetry = '"/circuit-breaker"' in chat_internal
    compose_has_cb = "CB_FAILURE_THRESHOLD" in compose_txt and "CB_RECOVERY_TIMEOUT_SECONDS" in compose_txt

    all_ok = (
        pizarra_timeout_s <= 1.0
        and chat_timeout_ms <= 1000
        and pizarra_has_cb
        and pizarra_has_bulkhead
        and pizarra_has_stale
        and chat_has_cb
        and chat_has_bulkhead
        and chat_has_stale
        and chat_has_telemetry
        and compose_has_cb
    )

    return {
        "all_ok": all_ok,
        "pizarra_timeout_seconds": pizarra_timeout_s,
        "chat_timeout_ms": chat_timeout_ms,
        "pizarra_circuit_breaker": pizarra_has_cb,
        "pizarra_bulkhead": pizarra_has_bulkhead,
        "pizarra_stale_while_error": pizarra_has_stale,
        "chat_circuit_breaker": chat_has_cb,
        "chat_bulkhead": chat_has_bulkhead,
        "chat_stale_while_error": chat_has_stale,
        "chat_telemetry_endpoint": chat_has_telemetry,
        "compose_cb_env": compose_has_cb,
    }


def _purge_app_modules() -> None:
    for mod_name in list(sys.modules.keys()):
        if mod_name == "app" or mod_name.startswith("app."):
            sys.modules.pop(mod_name, None)


def _snapshot_app_modules() -> dict[str, Any]:
    return {k: v for k, v in sys.modules.items() if k == "app" or k.startswith("app.")}


def _restore_app_modules(snapshot: dict[str, Any]) -> None:
    _purge_app_modules()
    sys.modules.update(snapshot)


def mint_jwt(user_id: str, name: str | None = None) -> str:
    import jwt

    now = dt.datetime.now(dt.UTC)
    payload = {
        "sub": user_id,
        "name": name or user_id.title(),
        "iss": "collaboard-auth",
        "iat": int(now.timestamp()),
        "exp": int((now + dt.timedelta(minutes=15)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET_TEST, algorithm="HS256")


def run_inprocess_suite(repo_root: pathlib.Path) -> dict[str, Any]:
    """Ejecuta el escenario completo R4 levantando `collaboration-api` (PDP) y `pizarra-api` (PEP)."""
    import httpx
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    cfg_info = inspect_static_config(repo_root)
    record_check(
        "R4-01",
        cfg_info["all_ok"],
        "Configuración de resiliencia PEP->PDP en Pizarra, Chat y Compose",
        (
            f"pizarra_timeout={cfg_info['pizarra_timeout_seconds']}s, "
            f"chat_timeout={cfg_info['chat_timeout_ms']}ms, "
            f"pizarra_cb={cfg_info['pizarra_circuit_breaker']}, "
            f"chat_cb={cfg_info['chat_circuit_breaker']}, "
            f"bulkhead={cfg_info['pizarra_bulkhead'] and cfg_info['chat_bulkhead']}"
        ),
        cfg_info,
    )

    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="r4_cb_"))

    # 1. Cargar collaboration-api (PDP real)
    collab_dir = repo_root / "colaboracion-module"
    os.environ["BOARD_DATABASE_URL"] = f"sqlite:///{tmp_dir / 'board_db.sqlite'}"
    os.environ["DATABASE_URL"] = os.environ["BOARD_DATABASE_URL"]
    os.environ["JWT_SECRET"] = JWT_SECRET_TEST
    os.environ["JWT_ISSUER"] = "collaboard-auth"
    os.environ["AUTH_DEV_MODE"] = "false"
    os.environ["FRONTEND_URL"] = "https://localhost:8443"
    os.environ["ALLOWED_ORIGINS"] = "https://localhost:8443,http://localhost:8088"
    os.environ["INTERNAL_SERVICE_TOKEN"] = SERVICE_TOKEN_TEST
    os.environ["OUTBOX_ENABLED"] = "false"
    os.environ["AUTHZ_DECISION_TTL_SECONDS"] = "2"

    _purge_app_modules()
    sys.path.insert(0, str(collab_dir))
    try:
        collab_db = importlib.import_module("app.database")
        collab_main = importlib.import_module("app.main")
        collab_db.Base.metadata.drop_all(bind=collab_db.engine)
        collab_db.Base.metadata.create_all(bind=collab_db.engine)
        collab_app = collab_main.app
        collab_modules = _snapshot_app_modules()
    finally:
        sys.path.pop(0)

    collab_client = TestClient(collab_app)

    # 2. Cargar pizarra-api (PEP real)
    pizarra_dir = repo_root / "pizarra-module" / "pizarra-backend"
    os.environ["CANVAS_DATABASE_URL"] = f"sqlite:///{tmp_dir / 'canvas_db.sqlite'}"
    os.environ["DATABASE_URL"] = os.environ["CANVAS_DATABASE_URL"]
    os.environ["COLABORACION_SERVICE_URL"] = "http://collaboration-api:8000"
    os.environ["INTERNAL_SERVICE_TOKEN"] = SERVICE_TOKEN_TEST
    os.environ["AUTHZ_CACHE_TTL_SECONDS"] = "0.20"
    os.environ["ROLE_RECHECK_SECONDS"] = "0.05"
    os.environ["CB_FAILURE_THRESHOLD"] = "3"
    os.environ["CB_RECOVERY_TIMEOUT_SECONDS"] = "1.80"
    os.environ["CB_HTTP_TIMEOUT_SECONDS"] = "0.25"
    os.environ["CB_BULKHEAD_MAX_CONCURRENCY"] = "3"
    os.environ["CB_STALE_READONLY_TTL_SECONDS"] = "20.0"
    os.environ["AUTOSAVE_DEBOUNCE_SECONDS"] = "60"
    os.environ["LEGACY_BOARDS_ROUTES_ENABLED"] = "false"

    _purge_app_modules()
    sys.path.insert(0, str(pizarra_dir))
    try:
        pizarra_db = importlib.import_module("app.database")
        pizarra_main = importlib.import_module("app.main")
        pizarra_ic = importlib.import_module("app.internal_client")
        pizarra_pmodels = importlib.import_module("app.persistence.models")
        pizarra_db.Base.metadata.drop_all(bind=pizarra_db.engine)
        pizarra_pmodels.BoardState.__table__.create(bind=pizarra_db.engine, checkfirst=True)
        pizarra_pmodels.BoardVersion.__table__.create(bind=pizarra_db.engine, checkfirst=True)
        pizarra_pmodels.PurgedBoard.__table__.create(bind=pizarra_db.engine, checkfirst=True)
        pizarra_app = pizarra_main.app
        pizarra_modules = _snapshot_app_modules()
    finally:
        sys.path.pop(0)

    # Inyector de fallos controlado sobre el canal HTTP PEP -> PDP
    fault_state: dict[str, Any] = {
        "mode": "healthy",  # healthy | down_503 | slow_hang
        "delay_s": 0.0,
        "pdp_network_calls": 0,
        "concurrent_in_flight": 0,
        "peak_concurrent_in_flight": 0,
    }

    class FaultInjectablePDPTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            fault_state["pdp_network_calls"] += 1
            fault_state["concurrent_in_flight"] += 1
            fault_state["peak_concurrent_in_flight"] = max(
                fault_state["peak_concurrent_in_flight"],
                fault_state["concurrent_in_flight"],
            )
            try:
                if fault_state["delay_s"] > 0:
                    await asyncio.sleep(fault_state["delay_s"])

                if fault_state["mode"] == "down_503":
                    return httpx.Response(503, json={"detail": "PDP fuera de servicio (fallo inyectado)"})

                if fault_state["mode"] == "slow_hang":
                    # Simula un PDP colgado esperando por board-db; si el PEP no tiene timeout corto,
                    # cada llamada paga toda la demora (acotada a 0.35 s para no tardar minutos).
                    await asyncio.sleep(0.35)
                    return httpx.Response(504, json={"detail": "Gateway Timeout hacia board-db"})

                path_with_query = request.url.raw_path.decode("utf-8")
                saved_mods = _snapshot_app_modules()
                _restore_app_modules(collab_modules)
                try:
                    resp = collab_client.request(
                        method=request.method,
                        url=path_with_query,
                        headers=dict(request.headers),
                        content=request.content,
                    )
                finally:
                    _restore_app_modules(saved_mods)

                return httpx.Response(
                    status_code=resp.status_code,
                    headers=dict(resp.headers),
                    content=resp.content,
                )
            finally:
                fault_state["concurrent_in_flight"] = max(0, fault_state["concurrent_in_flight"] - 1)

    mock_http_client = httpx.AsyncClient(
        transport=FaultInjectablePDPTransport(),
        timeout=getattr(pizarra_ic, "INTERNAL_TIMEOUT", 5.0),
    )
    pizarra_ic.get_http_client = lambda: mock_http_client  # type: ignore[assignment]
    if hasattr(pizarra_ic, "invalidate_access_cache"):
        pizarra_ic.invalidate_access_cache()
    if hasattr(pizarra_ic, "reset_circuit_breaker"):
        pizarra_ic.reset_circuit_breaker()

    def call_collab(method: str, path: str, token: str, json_body: Any = None):
        _restore_app_modules(collab_modules)
        return collab_client.request(
            method,
            path,
            headers={"Authorization": f"Bearer {token}"},
            json=json_body,
        )

    ana_jwt = mint_jwt("ana", "Ana Owner")
    beto_jwt = mint_jwt("beto", "Beto Editor")
    intruso_jwt = mint_jwt("intruso", "Intruso Externo")
    nuevo_jwt = mint_jwt("carla", "Carla No Cacheada")

    # Crear tablero real en collaboration-api (Ana=owner, Beto=editor)
    r_board = call_collab("POST", "/boards", ana_jwt, {"name": "Tablero Resiliencia R4"})
    assert r_board.status_code == 201, r_board.text
    board_id = r_board.json()["id"]
    r_inv = call_collab("POST", f"/boards/{board_id}/invite", ana_jwt, {"role": "editor"})
    assert r_inv.status_code == 201, r_inv.text
    inv_token = r_inv.json()["token"]
    r_join = call_collab("POST", f"/invites/{inv_token}/accept", beto_jwt)
    assert r_join.status_code == 200, r_join.text

    _restore_app_modules(pizarra_modules)
    latency_summary: dict[str, Any] = {}

    try:
        with TestClient(pizarra_app) as piz_client:
            # --- R4-02: Telemetría interna protegida por X-Service-Token ---
            r_unauth = piz_client.get("/internal/canvas/circuit-breaker")
            r_cb = piz_client.get(
                "/internal/canvas/circuit-breaker",
                headers={"X-Service-Token": SERVICE_TOKEN_TEST},
            )
            cb_telemetry_ok = (
                r_unauth.status_code == 401
                and r_cb.status_code == 200
                and r_cb.json().get("state") == "CLOSED"
            )
            record_check(
                "R4-02",
                cb_telemetry_ok,
                "Endpoint interno de telemetría /internal/canvas/circuit-breaker con X-Service-Token",
                f"sin_token={r_unauth.status_code}, con_token={r_cb.status_code}, body_keys={list(r_cb.json().keys()) if r_cb.status_code == 200 else []}",
                {"unauthenticated_status": r_unauth.status_code, "authenticated_status": r_cb.status_code},
            )

            # --- R4-03: 404 legítimos del PDP NO abren el Circuit Breaker ---
            for _ in range(6):
                r_out = piz_client.get(
                    f"/boards/{board_id}/state",
                    headers={"Authorization": f"Bearer {intruso_jwt}"},
                )
                assert r_out.status_code == 404
            has_cb_api = hasattr(pizarra_ic, "get_circuit_breaker_stats")
            cb_after_404 = pizarra_ic.get_circuit_breaker_stats() if has_cb_api else {"state": "NONE"}
            r4_03_ok = has_cb_api and cb_after_404.get("state") == "CLOSED" and cb_after_404.get("consecutive_failures") == 0
            record_check(
                "R4-03",
                r4_03_ok,
                "Respuestas 403/404 de negocio NO disparan el Circuit Breaker",
                f"state={cb_after_404.get('state')}, consecutive_failures={cb_after_404.get('consecutive_failures', 'N/A')}",
                cb_after_404,
            )

            # --- Sembrar sesiones activas (Ana owner y Beto editor en WS + estado inicial) ---
            with (
                piz_client.websocket_connect(f"/ws/boards/{board_id}?token={ana_jwt}") as ws_ana,
                piz_client.websocket_connect(f"/ws/boards/{board_id}?token={beto_jwt}") as ws_beto,
            ):
                sync_ana = ws_ana.receive_json()
                # Ana recibe presence cuando entra Beto
                sync_beto = ws_beto.receive_json()
                pres_ana = ws_ana.receive_json()
                assert sync_ana["type"] == "sync" and sync_beto["type"] == "sync"
                assert pres_ana["type"] == "presence"

                # Beto dibuja un rectángulo con el PDP sano
                ws_beto.send_json(
                    {
                        "type": "ops",
                        "ref": 1,
                        "ops": [
                            {
                                "op": "add",
                                "element": {
                                    "id": "rect-inicial",
                                    "type": "rectangle",
                                    "x": 20,
                                    "y": 30,
                                    "width": 120,
                                    "height": 80,
                                },
                            }
                        ],
                    }
                )
                msg_b1 = ws_beto.receive_json()
                if msg_b1["type"] == "ops":
                    msg_b1 = ws_beto.receive_json()
                assert msg_b1["type"] == "ack" and msg_b1["seq"] == 1
                # Consumir difusión en Ana
                _ = ws_ana.receive_json()

                # Esperar a que venza la caché fresca (0.20 s), manteniendo vigente la ventana stale (15 s)
                time.sleep(0.25)

                # --- R4-04 y R4-05: Inyectar fallo PDP colgado/caído y medir llamadas + latencia ---
                fault_state["mode"] = "slow_hang"
                calls_at_fault_start = fault_state["pdp_network_calls"]

                # Primeras 3 llamadas detectan la degradación y (en P4) abren el Circuit Breaker
                probe_latencies_ms: list[float] = []
                for _ in range(3):
                    t0 = time.perf_counter()
                    _ = piz_client.get(
                        f"/boards/{board_id}/state",
                        headers={"Authorization": f"Bearer {ana_jwt}"},
                    )
                    probe_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

                calls_after_probes = fault_state["pdp_network_calls"]
                cb_open_snapshot = (
                    pizarra_ic.get_circuit_breaker_stats() if has_cb_api else {"state": "NONE", "fast_fails": 0}
                )

                # Ráfaga de 20 evaluaciones en el PEP + 20 lecturas HTTP mientras el PDP sigue colgado
                async def _measure_pep_burst() -> list[float]:
                    samples: list[float] = []
                    for _ in range(20):
                        t_s = time.perf_counter()
                        await pizarra_ic.fetch_access_decision(
                            board_id, "ana", token=ana_jwt, action="canvas:view", bypass_cache=True
                        )
                        samples.append(round((time.perf_counter() - t_s) * 1000.0, 3))
                    return samples

                pep_latencies_ms = asyncio.run(_measure_pep_burst())
                pdp_calls_after_pep_burst = fault_state["pdp_network_calls"] - calls_after_probes

                burst_latencies_ms: list[float] = []
                burst_statuses: list[int] = []
                burst_degraded_headers: int = 0
                calls_before_http_burst = fault_state["pdp_network_calls"]
                for _ in range(20):
                    t0 = time.perf_counter()
                    r_burst = piz_client.get(
                        f"/boards/{board_id}/state",
                        headers={"Authorization": f"Bearer {ana_jwt}"},
                    )
                    burst_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))
                    burst_statuses.append(r_burst.status_code)
                    if r_burst.headers.get("X-Authz-Degraded") == "true":
                        burst_degraded_headers += 1

                pdp_calls_during_burst = fault_state["pdp_network_calls"] - calls_before_http_burst
                pep_p50_ms = percentile(pep_latencies_ms, 50)
                pep_p95_ms = percentile(pep_latencies_ms, 95)
                pep_total_ms = round(sum(pep_latencies_ms), 3)
                p50_ms = percentile(burst_latencies_ms, 50)
                p95_ms = percentile(burst_latencies_ms, 95)
                total_burst_ms = round(sum(burst_latencies_ms), 2)

                latency_summary = {
                    "probe_latencies_ms": probe_latencies_ms,
                    "burst_count": 20,
                    "pep_decision_p50_ms": pep_p50_ms,
                    "pep_decision_p95_ms": pep_p95_ms,
                    "pep_decision_total_ms": pep_total_ms,
                    "burst_p50_ms": p50_ms,
                    "burst_p95_ms": p95_ms,
                    "burst_mean_ms": round(statistics.mean(burst_latencies_ms), 3),
                    "burst_total_ms": total_burst_ms,
                    "pdp_calls_during_probes": calls_after_probes - calls_at_fault_start,
                    "pdp_calls_during_20_pep_decisions": pdp_calls_after_pep_burst,
                    "pdp_calls_during_20_req_burst": pdp_calls_during_burst,
                }

                r4_04_ok = (
                    cb_open_snapshot.get("state") == "OPEN"
                    and pdp_calls_after_pep_burst == 0
                    and pdp_calls_during_burst == 0
                )
                record_check(
                    "R4-04",
                    r4_04_ok,
                    "Apertura CLOSED -> OPEN tras 3 fallos y 0 llamadas de red durante la ráfaga",
                    f"state={cb_open_snapshot.get('state')}, llamadas_al_PDP_en_rafaga_de_20={pdp_calls_during_burst}/20",
                    {
                        "circuit_state": cb_open_snapshot.get("state"),
                        "pdp_calls_during_20_burst": pdp_calls_during_burst,
                    },
                )

                r4_05_ok = pep_p95_ms < 2.0 and p95_ms < 80.0 and pdp_calls_during_burst == 0
                record_check(
                    "R4-05",
                    r4_05_ok,
                    "Latencia Fail-Fast en estado OPEN (PEP p95 < 2 ms vs bloqueo por timeout)",
                    (
                        f"pep_p95={pep_p95_ms} ms (total_20={pep_total_ms} ms), "
                        f"http_e2e_p95={p95_ms} ms (total_20={total_burst_ms} ms)"
                    ),
                    latency_summary,
                )

                # --- R4-06: Supervivencia de WebSockets activos sin falso cierre 4403 ---
                fault_state["mode"] = "down_503"
                ws_ana_close_code: int | None = None
                ws_beto_close_code: int | None = None
                ws_beto_ops_error_code: str | None = None
                bg_types = {"presence", "saved", "save_error"}

                try:
                    ws_ana.send_json({"type": "ping"})
                    m_ana = ws_ana.receive_json()
                    while m_ana.get("type") in bg_types:
                        m_ana = ws_ana.receive_json()
                    if m_ana.get("type") != "pong":
                        ws_ana_close_code = -1
                except WebSocketDisconnect as exc:
                    ws_ana_close_code = exc.code

                try:
                    ws_beto.send_json({"type": "ops", "ref": 2, "ops": []})
                    m_beto = ws_beto.receive_json()
                    while m_beto.get("type") in bg_types:
                        m_beto = ws_beto.receive_json()
                    if m_beto.get("type") == "error":
                        ws_beto_ops_error_code = m_beto.get("code")
                except WebSocketDisconnect as exc:
                    ws_beto_close_code = exc.code

                ws_survived = ws_ana_close_code is None and ws_beto_close_code is None
                record_check(
                    "R4-06",
                    ws_survived,
                    "WebSockets colaborativos sobreviven caída temporal del PDP (0 falsos 4403)",
                    (
                        f"ana_close={ws_ana_close_code}, beto_close={ws_beto_close_code}, "
                        f"beto_ops_response={ws_beto_ops_error_code}"
                    ),
                    {
                        "ana_ws_close_code": ws_ana_close_code,
                        "beto_ws_close_code": ws_beto_close_code,
                        "beto_ops_error_code": ws_beto_ops_error_code,
                    },
                )

                # --- R4-07: Degradación elegante solo-lectura REST (Stale-While-Error) ---
                r4_07_ok = all(code == 200 for code in burst_statuses) and burst_degraded_headers == 20
                record_check(
                    "R4-07",
                    r4_07_ok,
                    "Lectura REST degradada Stale-While-Error (200 OK + X-Authz-Degraded: true)",
                    f"respuestas_200={burst_statuses.count(200)}/20, cabeceras_degraded={burst_degraded_headers}/20",
                    {
                        "ok_200_count": burst_statuses.count(200),
                        "degraded_header_count": burst_degraded_headers,
                    },
                )

                # --- R4-08: Seguridad Fail-Closed en mutaciones y usuarios no verificados ---
                r_mut_ver = piz_client.post(
                    f"/boards/{board_id}/versions",
                    headers={"Authorization": f"Bearer {ana_jwt}"},
                    json={"name": "Intento en caída"},
                )
                r_unknown_read = piz_client.get(
                    f"/boards/{board_id}/state",
                    headers={"Authorization": f"Bearer {nuevo_jwt}"},
                )
                ws_unknown_close: int | None = None
                try:
                    with piz_client.websocket_connect(f"/ws/boards/{board_id}?token={nuevo_jwt}") as ws_new:
                        _ = ws_new.receive_json()
                except WebSocketDisconnect as exc:
                    ws_unknown_close = exc.code

                r4_08_ok = (
                    r_mut_ver.status_code == 503
                    and r_unknown_read.status_code == 503
                    and ws_beto_ops_error_code == "pdp_degraded"
                    and ws_unknown_close in (1011, 1013)
                )
                record_check(
                    "R4-08",
                    r4_08_ok,
                    "Mutaciones y sujetos no cacheados fallan cerrado (503 / pdp_degraded / WS 1011)",
                    (
                        f"post_version={r_mut_ver.status_code}, unknown_get={r_unknown_read.status_code}, "
                        f"ws_ops={ws_beto_ops_error_code}, unknown_ws_close={ws_unknown_close}"
                    ),
                    {
                        "mutation_http_status": r_mut_ver.status_code,
                        "unverified_user_http_status": r_unknown_read.status_code,
                        "ws_mutation_error_code": ws_beto_ops_error_code,
                        "unverified_ws_close_code": ws_unknown_close,
                    },
                )

                # --- R4-10 (parte WS): Recuperación automática OPEN -> HALF_OPEN -> CLOSED ---
                fault_state["mode"] = "healthy"
                fault_state["delay_s"] = 0.0
                time.sleep(1.90)  # supera CB_RECOVERY_TIMEOUT_SECONDS (1.80 s)

                recovered_ws_ack = False
                if ws_survived:
                    ws_beto.send_json(
                        {
                            "type": "ops",
                            "ref": 3,
                            "ops": [
                                {
                                    "op": "add",
                                    "element": {
                                        "id": "rect-post-recovery",
                                        "type": "rectangle",
                                        "x": 60,
                                        "y": 60,
                                        "width": 90,
                                        "height": 50,
                                    },
                                }
                            ],
                        }
                    )
                    for _ in range(6):
                        m_rec = ws_beto.receive_json()
                        if m_rec.get("type") == "ack" and m_rec.get("ref") == 3 and m_rec.get("seq") == 2:
                            recovered_ws_ack = True
                            break

                cb_recovered = (
                    pizarra_ic.get_circuit_breaker_stats() if has_cb_api else {"state": "NONE", "transitions": 0}
                )

            # --- R4-09: Bulkhead de concurrencia máxima ---
            if hasattr(pizarra_ic, "reset_circuit_breaker"):
                pizarra_ic.reset_circuit_breaker()
            fault_state["mode"] = "healthy"
            fault_state["delay_s"] = 0.10
            fault_state["peak_concurrent_in_flight"] = 0

            async def _run_bulkhead_burst() -> dict[str, Any]:
                tasks = [
                    pizarra_ic.fetch_access_decision(
                        board_id,
                        f"concurrent-user-{idx}",
                        token=intruso_jwt,
                        action="canvas:view",
                        bypass_cache=True,
                    )
                    for idx in range(10)
                ]
                await asyncio.gather(*tasks)
                return pizarra_ic.get_circuit_breaker_stats() if has_cb_api else {}

            bh_stats = asyncio.run(_run_bulkhead_burst())
            fault_state["delay_s"] = 0.0
            peak_in_flight = fault_state["peak_concurrent_in_flight"]
            bh_rejections = int(bh_stats.get("bulkhead_rejections", 0))
            r4_09_ok = has_cb_api and peak_in_flight <= 3 and bh_rejections >= 7
            record_check(
                "R4-09",
                r4_09_ok,
                "Bulkhead limita llamadas simultáneas en vuelo hacia el PDP (<= max_concurrency)",
                f"pico_en_vuelo={peak_in_flight} (límite=3), rechazadas_por_bulkhead={bh_rejections}/10",
                {
                    "peak_concurrent_in_flight": peak_in_flight,
                    "configured_max_concurrency": 3,
                    "bulkhead_rejections": bh_rejections,
                },
            )

            # Registrar R4-10 al final para mantener numeración ordenada en el resumen
            r4_10_ok = (
                has_cb_api
                and cb_recovered.get("state") == "CLOSED"
                and int(cb_recovered.get("transitions", 0)) >= 2
                and recovered_ws_ack
            )
            record_check(
                "R4-10",
                r4_10_ok,
                "Autorrecuperación OPEN -> HALF_OPEN -> CLOSED y restauración de edición en vivo",
                (
                    f"final_state={cb_recovered.get('state')}, "
                    f"transitions={cb_recovered.get('transitions', 0)}, "
                    f"ws_editor_restored_ack={recovered_ws_ack}"
                ),
                {
                    "final_state": cb_recovered.get("state"),
                    "transitions": cb_recovered.get("transitions", 0),
                    "ws_editor_restored_ack": recovered_ws_ack,
                },
            )
    finally:
        asyncio.run(mock_http_client.aclose())

    return {
        "mode": "inprocess",
        "target_root": str(repo_root),
        "static_config": cfg_info,
        "latency": latency_summary,
    }


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], Any]:
    ctx = ssl._create_unverified_context()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip().startswith(("{", "[")) else raw
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return err.code, {k.lower(): v for k, v in err.headers.items()}, parsed


def run_live_docker_suite(repo_root: pathlib.Path, base_url: str) -> dict[str, Any]:
    """Ejecuta la prueba R4 contra el stack Docker Compose en ejecución (`docker compose stop/start`)."""
    cfg_info = inspect_static_config(repo_root)
    record_check(
        "R4-01",
        cfg_info["all_ok"],
        "Configuración estática PEP->PDP",
        f"pizarra_timeout={cfg_info['pizarra_timeout_seconds']}s, chat_timeout={cfg_info['chat_timeout_ms']}ms",
        cfg_info,
    )

    uid = int(time.time())
    email_ana = f"ana.r4.{uid}@example.com"
    st_reg, _, reg_body = _http_json(
        f"{base_url}/api/auth/register",
        method="POST",
        body={"name": "Ana R4", "email": email_ana, "password": "PasswordSegura123!"},
    )
    ana_token = reg_body.get("access_token", "") if isinstance(reg_body, dict) else ""
    auth_hdr = {"Authorization": f"Bearer {ana_token}"}

    st_b, _, b_body = _http_json(
        f"{base_url}/api/boards",
        method="POST",
        headers=auth_hdr,
        body={"name": "Tablero Live R4"},
    )
    board_id = b_body.get("id", "") if isinstance(b_body, dict) else ""

    # Sembrar caché en Pizarra y Chat leyendo estado y mensajes
    st_s0, _, _ = _http_json(f"{base_url}/api/pizarra/boards/{board_id}/state", headers=auth_hdr)
    st_c0, _, _ = _http_json(f"{base_url}/api/chat/boards/{board_id}/messages", headers=auth_hdr)

    try:
        subprocess.run(
            ["docker", "compose", "stop", "collaboration-api"],
            cwd=str(repo_root),
            check=True,
            capture_output=True,
            text=True,
        )
        time.sleep(2.5)  # expira caché fresca de 2 s

        # Disparar apertura del Circuit Breaker (3 sondas) y medir ráfaga fail-fast
        for _ in range(3):
            _http_json(f"{base_url}/api/pizarra/boards/{board_id}/state", headers=auth_hdr)
            _http_json(f"{base_url}/api/chat/boards/{board_id}/messages", headers=auth_hdr)

        latencies_ms: list[float] = []
        degraded_ok = 0
        for _ in range(10):
            t0 = time.perf_counter()
            st_deg, hdrs_deg, _ = _http_json(
                f"{base_url}/api/pizarra/boards/{board_id}/state", headers=auth_hdr
            )
            latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))
            if st_deg == 200 and hdrs_deg.get("x-authz-degraded") == "true":
                degraded_ok += 1

        st_mut, _, _ = _http_json(
            f"{base_url}/api/pizarra/boards/{board_id}/versions",
            method="POST",
            headers=auth_hdr,
            body={"name": "v-blocked"},
        )
        st_chat_mut, _, _ = _http_json(
            f"{base_url}/api/chat/boards/{board_id}/messages",
            method="POST",
            headers=auth_hdr,
            body={"text": "bloqueado", "client_message_id": f"r4-live-{uid}"},
        )

        p95 = percentile(latencies_ms, 95)
        record_check(
            "R4-LIVE-DEGRADED",
            degraded_ok == 10 and st_mut == 503 and st_chat_mut == 503,
            "Degradación solo-lectura y bloqueo fail-closed de mutaciones con collaboration-api detenido",
            f"reads_200_degraded={degraded_ok}/10, pizarra_post={st_mut}, chat_post={st_chat_mut}, p95={p95}ms",
            {"p95_ms": p95, "degraded_ok": degraded_ok},
        )
    finally:
        subprocess.run(
            ["docker", "compose", "start", "collaboration-api"],
            cwd=str(repo_root),
            check=False,
            capture_output=True,
            text=True,
        )

    time.sleep(6.0)
    st_rec, hdrs_rec, _ = _http_json(
        f"{base_url}/api/pizarra/boards/{board_id}/state", headers=auth_hdr
    )
    record_check(
        "R4-LIVE-RECOVERY",
        st_rec == 200 and hdrs_rec.get("x-authz-degraded") != "true",
        "Autorrecuperación tras reiniciar collaboration-api",
        f"status={st_rec}, x-authz-degraded={hdrs_rec.get('x-authz-degraded')}",
    )
    return {"mode": "http", "base_url": base_url, "seed_ok": st_reg in (200, 201) and st_b == 201 and st_s0 == 200 and st_c0 == 200}


def write_evidence(evidence_dir: pathlib.Path, extra: dict[str, Any]) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    # Ordenar CHECKS por código para presentación limpia
    ordered_checks = sorted(CHECKS, key=lambda item: item["code"])
    passed = sum(1 for c in ordered_checks if c["ok"])
    total = len(ordered_checks)

    summary = {
        "scenario": "R4",
        "title": "Circuit Breaker + Bulkhead + Timeout + Graceful Degradation (PEP <-> PDP)",
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "passed": passed,
        "failed": total - passed,
        "total": total,
        "all_passed": passed == total,
        **extra,
        "checks": ordered_checks,
    }

    (evidence_dir / "r4-resumen.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    if "latency" in extra and extra["latency"]:
        (evidence_dir / "r4-metricas-latencia.json").write_text(
            json.dumps(extra["latency"], indent=2, ensure_ascii=False), encoding="utf-8"
        )
    (evidence_dir / "r4-salida.txt").write_text("\n".join(OUTPUT_LINES) + "\n", encoding="utf-8")

    md_lines = [
        "# Evidencia Automatizada — Escenario R4 (Circuit Breaker + Bulkhead + Degradación Elegante)",
        "",
        f"- **Fecha UTC**: `{summary['generated_at']}`",
        f"- ** Árbol evaluado**: `{extra.get('target_root', SCRIPT_ROOT)}`",
        f"- **Modo**: `{extra.get('mode', 'inprocess')}`",
        f"- **Resultado global**: **{passed}/{total} comprobaciones en `OK`**",
        "",
        "| Código | Estado | Comprobación | Evidencia cuantitativa |",
        "| :--- | :---: | :--- | :--- |",
    ]
    for c in ordered_checks:
        state_badge = "OK" if c["ok"] else "FAIL"
        md_lines.append(f"| `{c['code']}` | **{state_badge}** | {c['title']} | {c['detail']} |")

    if extra.get("latency"):
        lat = extra["latency"]
        md_lines.extend(
            [
                "",
                "## Resumen de Latencia y Absorción de Fallos (Ráfaga de 20 peticiones bajo PDP colgado)",
                "",
                f"- **Llamadas HTTP al PDP durante las 3 sondas iniciales**: `{lat.get('pdp_calls_during_probes')}`",
                f"- **Llamadas HTTP al PDP durante la ráfaga de 20 solicitudes**: `{lat.get('pdp_calls_during_20_req_burst')}/20`",
                f"- **Latencia mediana (`p50`) en ráfaga**: `{lat.get('burst_p50_ms')} ms`",
                f"- **Latencia percentil 95 (`p95`) en ráfaga**: `{lat.get('burst_p95_ms')} ms`",
                f"- **Tiempo total acumulado (20 solicitudes)**: `{lat.get('burst_total_ms')} ms`",
            ]
        )

    (evidence_dir / "r4-reporte.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verificación automatizada del Escenario R4.")
    parser.add_argument(
        "--mode",
        choices=["inprocess", "http"],
        default="inprocess",
        help="inprocess (por defecto, reproducible sin Docker) o http (contra Docker Compose activo).",
    )
    parser.add_argument(
        "--target-root",
        type=pathlib.Path,
        default=SCRIPT_ROOT,
        help="Raíz del repositorio a evaluar (permite comparar P3 antes vs P4 después).",
    )
    parser.add_argument(
        "--base-url",
        default="https://localhost:8443",
        help="URL pública cuando se usa --mode http.",
    )
    parser.add_argument(
        "--check-config-only",
        action="store_true",
        help="Valida únicamente la configuración estática de archivos y termina.",
    )
    parser.add_argument(
        "--evidence",
        type=pathlib.Path,
        default=None,
        help="Directorio donde guardar r4-resumen.json, r4-reporte.md y r4-salida.txt.",
    )
    args = parser.parse_args()

    target_root = args.target_root.resolve()
    emit(f"=== Escenario R4 · Resiliencia PEP <-> PDP ({args.mode}) ===")
    emit(f"Repositorio evaluado: {target_root}")

    if args.check_config_only:
        cfg = inspect_static_config(target_root)
        record_check(
            "R4-01",
            cfg["all_ok"],
            "Configuración estática PEP->PDP",
            json.dumps(cfg, ensure_ascii=False),
            cfg,
        )
        extra: dict[str, Any] = {"mode": "check-config-only", "target_root": str(target_root)}
    elif args.mode == "http":
        extra = run_live_docker_suite(target_root, args.base_url.rstrip("/"))
    else:
        extra = run_inprocess_suite(target_root)

    passed = sum(1 for c in CHECKS if c["ok"])
    total = len(CHECKS)
    emit(f"\nResultado R4: {passed}/{total} comprobaciones OK.")

    if args.evidence is not None:
        write_evidence(args.evidence, extra)
        emit(f"Evidencia guardada en: {args.evidence}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())

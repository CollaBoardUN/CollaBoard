"""Pruebas unitarias y de integración del Escenario R4 en `pizarra-api`.

Verifica:
1. Transiciones `CLOSED -> OPEN -> HALF_OPEN -> CLOSED` del Circuit Breaker ante fallos `5xx`/red.
2. Respuestas `403`/`404` legítimas del PDP NO abren el circuito y purgan caché fresca + stale.
3. Fail-fast (`< 5 ms`, 0 llamadas de red) mientras el circuito está `OPEN`.
4. Bulkhead de concurrencia máxima (`CB_BULKHEAD_MAX_CONCURRENCY`) rechaza exceso concurrente.
5. Degradación elegante `Stale-While-Error`:
   - `GET /boards/{id}/state` sigue respondiendo `200 OK` con `X-Authz-Degraded: true`.
   - `POST /boards/{id}/versions` falla cerrado con `503 Service Unavailable`.
   - WebSocket activo NO se expulsa con un falso `4403`; rechaza `ops` con `pdp_degraded`
     y restaura automáticamente el rol `editor` cuando el PDP se recupera.
6. Endpoint interno `GET /internal/canvas/circuit-breaker` protegido por `X-Service-Token`.
"""

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from app import internal_client, permissions
from app.main import app
from app.routers import ws
from tests.conftest import auth, token_for


def _reset_r4_state(monkeypatch) -> None:
    internal_client.invalidate_access_cache()
    internal_client.reset_circuit_breaker()
    monkeypatch.setattr(internal_client, "AUTHZ_CACHE_TTL_SECONDS", 0.15)
    monkeypatch.setattr(internal_client, "CB_FAILURE_THRESHOLD", 3)
    monkeypatch.setattr(internal_client, "CB_RECOVERY_TIMEOUT_SECONDS", 0.25)
    monkeypatch.setattr(internal_client, "CB_HTTP_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(internal_client, "CB_BULKHEAD_MAX_CONCURRENCY", 2)
    monkeypatch.setattr(internal_client, "CB_STALE_READONLY_TTL_SECONDS", 10.0)


def test_circuit_breaker_ciclo_completo_y_404_no_abre_circuito(monkeypatch):
    _reset_r4_state(monkeypatch)
    pdp_up = True
    pdp_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pdp_calls
        pdp_calls += 1
        user_id = request.url.params.get("user_id", "")
        if not pdp_up:
            return httpx.Response(503, json={"detail": "PDP en reinicio"})
        if user_id == "intruso":
            return httpx.Response(404, json={"detail": "Tablero no encontrado"})
        return httpx.Response(
            200,
            json={
                "board_id": "b-r4-1",
                "user_id": user_id,
                "role": "editor",
                "exists": True,
                "allowed": True,
                "permissions": ["canvas:view", "canvas:edit", "canvas:cursor", "canvas:resync"],
                "cache_ttl_seconds": 1,
            },
        )

    async def scenario():
        nonlocal pdp_up
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as mock_client:
            monkeypatch.setattr(internal_client, "get_http_client", lambda: mock_client)

            # 1) Diez respuestas 404 seguidas NO deben abrir el Circuit Breaker
            for _ in range(5):
                d404 = await internal_client.fetch_access_decision(
                    "b-r4-1", "intruso", action="canvas:view", bypass_cache=True
                )
                assert d404.exists is False
                assert d404.pdp_unavailable is False
            assert internal_client.get_circuit_breaker_stats()["state"] == "CLOSED"

            # 2) Sembrar decisión positiva para Beto (editor)
            d_ok = await internal_client.fetch_access_decision(
                "b-r4-1", "beto", action="canvas:edit"
            )
            assert d_ok.allowed is True
            assert d_ok.degraded is False

            # Esperar a que venza el TTL fresco (0.15 s) pero NO el stale (10 s)
            await asyncio.sleep(0.18)

            # 3) Caída del PDP: tras 3 fallos consecutivos pasa a OPEN
            pdp_up = False
            calls_before_outage = pdp_calls
            for _ in range(3):
                d_deg = await internal_client.fetch_access_decision(
                    "b-r4-1", "beto", action="canvas:view", bypass_cache=True
                )
                assert d_deg.degraded is True
                assert d_deg.allowed is True
                assert d_deg.role == "viewer"

            stats_open = internal_client.get_circuit_breaker_stats()
            assert stats_open["state"] == "OPEN"
            assert pdp_calls == calls_before_outage + 3

            # 4) En OPEN, 10 peticiones fallan rápido (< 5 ms) con 0 llamadas de red al PDP
            t0 = time.perf_counter()
            for _ in range(10):
                d_read = await internal_client.fetch_access_decision(
                    "b-r4-1", "beto", action="canvas:view", bypass_cache=True
                )
                d_write = await internal_client.fetch_access_decision(
                    "b-r4-1", "beto", action="canvas:edit", bypass_cache=True
                )
                d_unknown = await internal_client.fetch_access_decision(
                    "b-r4-1", "desconocido", action="canvas:view", bypass_cache=True
                )
                assert d_read.allowed is True and d_read.degraded is True
                assert d_write.allowed is False and d_write.degraded is True
                assert d_unknown.allowed is False and d_unknown.exists is False
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert elapsed_ms < 25.0
            assert pdp_calls == calls_before_outage + 3
            assert internal_client.get_circuit_breaker_stats()["fast_fails"] == 30

            # 5) Tras CB_RECOVERY_TIMEOUT_SECONDS pasa a HALF_OPEN y al revivir cierra a CLOSED
            await asyncio.sleep(0.28)
            assert internal_client.get_circuit_breaker_stats()["state"] == "HALF_OPEN"
            pdp_up = True
            d_recovered = await internal_client.fetch_access_decision(
                "b-r4-1", "beto", action="canvas:edit", bypass_cache=True
            )
            assert d_recovered.allowed is True
            assert d_recovered.role == "editor"
            assert d_recovered.degraded is False
            assert internal_client.get_circuit_breaker_stats()["state"] == "CLOSED"

    asyncio.run(scenario())


def test_bulkhead_limita_concurrencia_hacia_pdp_lento(monkeypatch):
    _reset_r4_state(monkeypatch)
    monkeypatch.setattr(internal_client, "CB_BULKHEAD_MAX_CONCURRENCY", 2)
    monkeypatch.setattr(internal_client, "CB_HTTP_TIMEOUT_SECONDS", 0.5)

    class SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.12)
            return httpx.Response(
                200,
                json={
                    "board_id": "b-bh",
                    "user_id": request.url.params.get("user_id", "u"),
                    "role": "viewer",
                    "exists": True,
                    "allowed": True,
                    "permissions": ["canvas:view"],
                    "cache_ttl_seconds": 1,
                },
            )

    async def scenario():
        async with httpx.AsyncClient(transport=SlowTransport()) as slow_client:
            monkeypatch.setattr(internal_client, "get_http_client", lambda: slow_client)
            results = await asyncio.gather(
                *[
                    internal_client.fetch_access_decision(
                        "b-bh", f"u-{i}", action="canvas:view", bypass_cache=True
                    )
                    for i in range(6)
                ]
            )
            stats = internal_client.get_circuit_breaker_stats()
            assert stats["bulkhead_rejections"] >= 4
            assert sum(1 for r in results if r.allowed) == 2

    asyncio.run(scenario())


def test_http_y_websocket_sobreviven_caida_pdp_sin_falso_4403(monkeypatch):
    """Restaura get_role_remote real para probar el flujo completo HTTP + WS de Pizarra."""
    _reset_r4_state(monkeypatch)
    monkeypatch.setattr(permissions, "get_role_remote", permissions._DEFAULT_GET_ROLE_REMOTE)
    monkeypatch.setattr(ws, "get_role_remote", ws._DEFAULT_WS_GET_ROLE_REMOTE)
    monkeypatch.setattr(ws, "ROLE_RECHECK_SECONDS", 0.05)

    pdp_up = True

    def handler(request: httpx.Request) -> httpx.Response:
        user_id = request.url.params.get("user_id", "")
        if not pdp_up:
            return httpx.Response(503, json={"detail": "PDP caído"})
        if user_id == "ana":
            return httpx.Response(
                200,
                json={
                    "board_id": "b-ws-r4",
                    "user_id": "ana",
                    "role": "editor",
                    "exists": True,
                    "allowed": True,
                    "permissions": [
                        "canvas:view",
                        "canvas:edit",
                        "canvas:draft",
                        "canvas:cursor",
                        "canvas:resync",
                        "canvas:version:list",
                        "canvas:version:read",
                        "canvas:version:create",
                    ],
                    "cache_ttl_seconds": 1,
                },
            )
        return httpx.Response(404, json={"detail": "No miembro"})

    transport = httpx.MockTransport(handler)
    mock_client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(internal_client, "get_http_client", lambda: mock_client)

    try:
        with TestClient(app) as c:
            ana_hdrs = auth("ana", "Ana")
            ana_jwt = token_for("ana", "Ana")

            # 1) Endpoint interno de telemetría exige X-Service-Token
            assert c.get("/internal/canvas/circuit-breaker").status_code == 401
            cb_ok = c.get(
                "/internal/canvas/circuit-breaker",
                headers={"X-Service-Token": internal_client.INTERNAL_SERVICE_TOKEN},
            )
            assert cb_ok.status_code == 200
            assert cb_ok.json()["state"] == "CLOSED"

            # 2) Conectar WS de Ana mientras el PDP está sano y aplicar un trazo
            with c.websocket_connect(f"/ws/boards/b-ws-r4?token={ana_jwt}") as sock:
                sync_msg = sock.receive_json()
                assert sync_msg["type"] == "sync"
                assert sync_msg["you"]["role"] == "editor"

                sock.send_json(
                    {
                        "type": "ops",
                        "ref": 1,
                        "ops": [
                            {
                                "op": "add",
                                "element": {
                                    "id": "el-1",
                                    "type": "rectangle",
                                    "x": 10,
                                    "y": 10,
                                    "width": 50,
                                    "height": 40,
                                },
                            }
                        ],
                    }
                )
                ack1 = sock.receive_json()
                if ack1["type"] == "ops":
                    ack1 = sock.receive_json()
                assert ack1["type"] == "ack"
                assert ack1["seq"] == 1

                # 3) Tumbamos el PDP y dejamos vencer el TTL fresco (0.15 s)
                pdp_up = False
                time.sleep(0.2)

                # Lectura REST sigue funcionando en modo degradado (200 + X-Authz-Degraded: true)
                r_state = c.get("/boards/b-ws-r4/state", headers=ana_hdrs)
                assert r_state.status_code == 200
                assert r_state.headers.get("X-Authz-Degraded") == "true"

                # Escritura REST falla cerrado con 503 (NO 200, NO 404)
                r_ver = c.post("/boards/b-ws-r4/versions", json={"name": "v1"}, headers=ana_hdrs)
                assert r_ver.status_code == 503

                # Usuario desconocido falla cerrado con 503
                r_stranger = c.get("/boards/b-ws-r4/state", headers=auth("intruso", "Intruso"))
                assert r_stranger.status_code == 503

                # El WebSocket activo NO se cierra con 4403: ping da pong y ops da pdp_degraded
                sock.send_json({"type": "ping"})
                # Puede llegar presence (cambio de rol editor -> viewer) antes de pong
                msg = sock.receive_json()
                if msg["type"] == "presence":
                    msg = sock.receive_json()
                assert msg["type"] == "pong"

                sock.send_json({"type": "ops", "ref": 2, "ops": []})
                err = sock.receive_json()
                if err["type"] == "presence":
                    err = sock.receive_json()
                assert err["type"] == "error"
                assert err["code"] == "pdp_degraded"

                # 4) Recuperamos el PDP y esperamos el cooldown del Circuit Breaker (0.25 s)
                pdp_up = True
                time.sleep(0.3)

                sock.send_json({"type": "ops", "ref": 3, "ops": []})
                recovered_msg = sock.receive_json()
                if recovered_msg["type"] == "presence":
                    recovered_msg = sock.receive_json()
                assert recovered_msg["type"] == "ack"
                assert recovered_msg["ref"] == 3
    finally:
        asyncio.run(mock_client.aclose())

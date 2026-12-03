"""Cliente HTTP asíncrono del Policy Enforcement Point (PEP) de Pizarra hacia el PDP (Colaboración).

Implementa las tácticas combinadas de Seguridad (S5) y Confiabilidad (R4):
- Cache-Aside de corta vida (`AUTHZ_CACHE_TTL_SECONDS`, 2 s) para decisiones frescas.
- Timeout corto (`CB_HTTP_TIMEOUT_SECONDS`, 0.8 s) para acotar bloqueos ante lentitud del PDP.
- Bulkhead (`CB_BULKHEAD_MAX_CONCURRENCY`, 16) para aislar concurrencia saliente hacia el PDP.
- Circuit Breaker de tres estados (`CLOSED` -> `OPEN` -> `HALF_OPEN` -> `CLOSED`) que falla rápido
  (`< 2 ms`, 0 llamadas de red) cuando `collaboration-api` encadena fallos de transporte o `5xx`,
  sin confundir respuestas legítimas `403`/`404` con fallos de infraestructura.
- Degradación elegante (`Stale-While-Error` solo-lectura, hasta `CB_STALE_READONLY_TTL_SECONDS`):
  preserva lecturas y WebSockets activos de miembros previamente verificados degradándolos a
  `viewer`, mientras rechaza *fail-closed* toda mutación y cualquier sujeto no verificado.
"""

import asyncio
import enum
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import (
    AUTHZ_CACHE_TTL_SECONDS,
    CB_BULKHEAD_MAX_CONCURRENCY,
    CB_FAILURE_THRESHOLD,
    CB_HTTP_TIMEOUT_SECONDS,
    CB_RECOVERY_TIMEOUT_SECONDS,
    CB_STALE_READONLY_TTL_SECONDS,
    COLABORACION_SERVICE_URL,
    INTERNAL_SERVICE_TOKEN,
)

log = logging.getLogger(__name__)

# Acciones estrictamente de lectura/presencia permitidas durante degradación controlada (R4).
READONLY_CANVAS_ACTIONS: frozenset[str] = frozenset(
    {
        "canvas:view",
        "canvas:cursor",
        "canvas:resync",
        "canvas:version:list",
        "canvas:version:read",
    }
)

# Timeout acotado por llamada PEP -> PDP (R4: 0.8 s por defecto en vez de 5.0 s de P3).
INTERNAL_TIMEOUT = CB_HTTP_TIMEOUT_SECONDS

# Cliente persistente reutilizable
_client: httpx.AsyncClient | None = None


class CircuitState(enum.StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass(frozen=True)
class AccessDecision:
    """Decisión de autorización emitida por el PDP (`collaboration-api`) o degradada por R4."""

    exists: bool
    role: str | None
    permissions: frozenset[str]
    allowed: bool
    expires_at: float
    stale_until: float = 0.0
    degraded: bool = False
    pdp_unavailable: bool = False


class CircuitBreaker:
    """Interruptor de circuito asíncrono para aislar fallos del PDP (`collaboration-api`)."""

    def __init__(self) -> None:
        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures: int = 0
        self._opened_at: float = 0.0
        self._half_open_in_flight: bool = False
        self._transitions: int = 0
        self._total_failures: int = 0
        self._total_successes: int = 0
        self._fast_fails: int = 0
        self._bulkhead_rejections: int = 0
        self._stale_readonly_fallbacks: int = 0
        self._fail_closed_rejections: int = 0

    @property
    def state(self) -> CircuitState:
        if (
            self._state == CircuitState.OPEN
            and time.monotonic() - self._opened_at >= CB_RECOVERY_TIMEOUT_SECONDS
        ):
            return CircuitState.HALF_OPEN
        return self._state

    def allow_request(self) -> tuple[bool, bool]:
        """Devuelve `(allowed, is_half_open_probe)`.

        - `CLOSED`: permite la llamada.
        - `OPEN`: si venció `CB_RECOVERY_TIMEOUT_SECONDS`, pasa a `HALF_OPEN` y deja pasar
          exactamente 1 sonda; de lo contrario rechaza inmediatamente (*fail-fast*).
        - `HALF_OPEN`: mientras la sonda está en vuelo, rechaza llamadas concurrentes (*fail-fast*).
        """
        now = time.monotonic()
        if self._state == CircuitState.CLOSED:
            return True, False

        if self._state == CircuitState.OPEN:
            if now - self._opened_at >= CB_RECOVERY_TIMEOUT_SECONDS:
                self._transition_to(CircuitState.HALF_OPEN)
                self._half_open_in_flight = True
                return True, True
            self._fast_fails += 1
            return False, False

        # HALF_OPEN
        if not self._half_open_in_flight:
            self._half_open_in_flight = True
            return True, True
        self._fast_fails += 1
        return False, False

    def record_success(self) -> None:
        """Registra respuesta válida del PDP (`200`, `403` o `404`)."""
        self._total_successes += 1
        self._consecutive_failures = 0
        self._half_open_in_flight = False
        if self._state != CircuitState.CLOSED:
            self._transition_to(CircuitState.CLOSED)

    def record_failure(self) -> None:
        """Registra fallo de infraestructura del PDP (timeout, error de red o `HTTP >= 500`)."""
        self._total_failures += 1
        self._consecutive_failures += 1
        was_half_open = self._state == CircuitState.HALF_OPEN
        self._half_open_in_flight = False

        if was_half_open or self._consecutive_failures >= max(1, CB_FAILURE_THRESHOLD):
            self._opened_at = time.monotonic()
            if self._state != CircuitState.OPEN:
                self._transition_to(CircuitState.OPEN)

    def record_bulkhead_rejection(self) -> None:
        self._bulkhead_rejections += 1

    def record_degraded_fallback(self, allowed_readonly: bool) -> None:
        if allowed_readonly:
            self._stale_readonly_fallbacks += 1
        else:
            self._fail_closed_rejections += 1

    def record_fail_closed(self) -> None:
        self._fail_closed_rejections += 1

    def _transition_to(self, new_state: CircuitState) -> None:
        prev = self._state
        self._state = new_state
        self._transitions += 1
        log.warning(
            "Circuit Breaker PEP->PDP transicionó %s -> %s (fallos consecutivos=%d)",
            prev.value,
            new_state.value,
            self._consecutive_failures,
        )

    def reset(self) -> None:
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at = 0.0
        self._half_open_in_flight = False
        self._transitions = 0
        self._total_failures = 0
        self._total_successes = 0
        self._fast_fails = 0
        self._bulkhead_rejections = 0
        self._stale_readonly_fallbacks = 0
        self._fail_closed_rejections = 0

    def stats(self, bulkhead_in_flight: int, bulkhead_max: int) -> dict[str, Any]:
        now = time.monotonic()
        retry_after = 0.0
        if self._state == CircuitState.OPEN:
            retry_after = max(0.0, CB_RECOVERY_TIMEOUT_SECONDS - (now - self._opened_at))
        return {
            "service": "pizarra-api",
            "target": "collaboration-api",
            "state": self.state.value,
            "consecutive_failures": self._consecutive_failures,
            "failure_threshold": CB_FAILURE_THRESHOLD,
            "recovery_timeout_seconds": CB_RECOVERY_TIMEOUT_SECONDS,
            "http_timeout_seconds": CB_HTTP_TIMEOUT_SECONDS,
            "stale_readonly_ttl_seconds": CB_STALE_READONLY_TTL_SECONDS,
            "retry_after_seconds": round(retry_after, 3),
            "transitions": self._transitions,
            "total_successes": self._total_successes,
            "total_failures": self._total_failures,
            "fast_fails": self._fast_fails,
            "bulkhead_in_flight": bulkhead_in_flight,
            "bulkhead_max_concurrency": bulkhead_max,
            "bulkhead_rejections": self._bulkhead_rejections,
            "stale_readonly_fallbacks": self._stale_readonly_fallbacks,
            "fail_closed_rejections": self._fail_closed_rejections,
        }


# Caché en memoria (Cache-Aside + Stale-While-Error) indexada por (board_id, user_id).
_decision_cache: dict[tuple[str, str], AccessDecision] = {}
_cache_stats: dict[str, int] = {"hits": 0, "misses": 0, "invalidations": 0}
_circuit_breaker = CircuitBreaker()
_bulkhead_in_flight: int = 0


def get_http_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=CB_HTTP_TIMEOUT_SECONDS)
    return _client


async def close_http_client() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
        _client = None


def invalidate_access_cache(board_id: str | None = None, user_id: str | None = None) -> None:
    """Invalida entradas de la caché fresca y stale del PEP (por tablero, por usuario o total)."""
    _cache_stats["invalidations"] += 1
    if board_id is None and user_id is None:
        _decision_cache.clear()
        return
    keys_to_remove = [
        key
        for key in _decision_cache
        if (board_id is None or key[0] == board_id) and (user_id is None or key[1] == user_id)
    ]
    for key in keys_to_remove:
        _decision_cache.pop(key, None)


def reset_circuit_breaker() -> None:
    """Restablece el estado y las métricas del Circuit Breaker (útil en suites de prueba)."""
    global _bulkhead_in_flight
    _circuit_breaker.reset()
    _bulkhead_in_flight = 0


def get_access_cache_stats() -> dict[str, int]:
    """Contadores del PEP para pruebas y diagnóstico de rendimiento (Cache-Aside)."""
    return {**_cache_stats, "entries": len(_decision_cache)}


def get_circuit_breaker_stats() -> dict[str, Any]:
    """Telemetría del Circuit Breaker y Bulkhead del PEP de Pizarra (Escenario R4)."""
    return _circuit_breaker.stats(
        bulkhead_in_flight=_bulkhead_in_flight,
        bulkhead_max=max(1, CB_BULKHEAD_MAX_CONCURRENCY),
    )


def _degraded_or_fail_closed(
    cache_key: tuple[str, str],
    action: str | None,
    now: float,
) -> AccessDecision:
    """Aplica degradación elegante solo-lectura (`Stale-While-Error`) o falla cerrado (`503`)."""
    cached = _decision_cache.get(cache_key)
    if (
        cached is not None
        and cached.exists
        and cached.role is not None
        and cached.stale_until > now
    ):
        allowed_readonly = action in READONLY_CANVAS_ACTIONS if action is not None else False
        _circuit_breaker.record_degraded_fallback(allowed_readonly)
        return AccessDecision(
            exists=True,
            role="viewer",
            permissions=READONLY_CANVAS_ACTIONS,
            allowed=allowed_readonly,
            expires_at=cached.expires_at,
            stale_until=cached.stale_until,
            degraded=True,
            pdp_unavailable=True,
        )

    _circuit_breaker.record_fail_closed()
    return AccessDecision(
        exists=False,
        role=None,
        permissions=frozenset(),
        allowed=False,
        expires_at=0.0,
        stale_until=0.0,
        degraded=False,
        pdp_unavailable=True,
    )


async def fetch_access_decision(
    board_id: str,
    user_id: str,
    token: str | None = None,
    action: str | None = None,
    *,
    bypass_cache: bool = False,
) -> AccessDecision:
    """Consulta al PDP con Cache-Aside (S5), Circuit Breaker, Bulkhead y Stale-While-Error (R4)."""
    global _bulkhead_in_flight
    ttl_cfg = AUTHZ_CACHE_TTL_SECONDS
    cache_key = (board_id, user_id)
    now = time.monotonic()

    # 1. Hit en caché fresca (S5 Cache-Aside)
    if not bypass_cache and ttl_cfg > 0:
        cached = _decision_cache.get(cache_key)
        if cached is not None and cached.expires_at > now:
            _cache_stats["hits"] += 1
            if not cached.exists or cached.role is None:
                return cached
            allowed = True if action is None else (action in cached.permissions)
            return AccessDecision(
                exists=cached.exists,
                role=cached.role,
                permissions=cached.permissions,
                allowed=allowed,
                expires_at=cached.expires_at,
                stale_until=cached.stale_until,
                degraded=False,
                pdp_unavailable=False,
            )

    _cache_stats["misses"] += 1

    # 2. Circuit Breaker (R4): si está OPEN (o HALF_OPEN ocupado), fallar rápido sin tocar red
    allowed_by_cb, is_probe = _circuit_breaker.allow_request()
    if not allowed_by_cb:
        return _degraded_or_fail_closed(cache_key, action, now)

    # 3. Bulkhead no bloqueante (R4): limita llamadas concurrentes en vuelo hacia el PDP
    max_concurrency = max(1, CB_BULKHEAD_MAX_CONCURRENCY)
    if _bulkhead_in_flight >= max_concurrency:
        if is_probe:
            _circuit_breaker._half_open_in_flight = False
        _circuit_breaker.record_bulkhead_rejection()
        return _degraded_or_fail_closed(cache_key, action, now)

    url = f"{COLABORACION_SERVICE_URL.rstrip('/')}/internal/boards/{board_id}/access"
    headers: dict[str, str] = {
        "X-User-Id": user_id,
        "Accept": "application/json",
        "X-Service-Token": INTERNAL_SERVICE_TOKEN,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}" if not token.startswith("Bearer ") else token
    params: dict[str, str] = {"user_id": user_id}
    if action:
        params["action"] = action

    _bulkhead_in_flight += 1
    try:
        client = get_http_client()
        resp = await asyncio.wait_for(
            client.get(url, params=params, headers=headers, timeout=CB_HTTP_TIMEOUT_SECONDS),
            timeout=CB_HTTP_TIMEOUT_SECONDS + 0.25,
        )

        if resp.status_code == 200:
            _circuit_breaker.record_success()
            data = resp.json()
            role = data.get("role")
            raw_perms = data.get("permissions")
            perms = (
                frozenset(str(p) for p in raw_perms) if isinstance(raw_perms, list) else frozenset()
            )
            pdp_ttl = float(data.get("cache_ttl_seconds") or ttl_cfg or 0.0)
            effective_ttl = min(ttl_cfg, pdp_ttl) if (ttl_cfg > 0 and pdp_ttl > 0) else ttl_cfg
            done_at = time.monotonic()
            stale_ttl = max(effective_ttl, CB_STALE_READONLY_TTL_SECONDS) if ttl_cfg > 0 else 0.0
            allowed = bool(data.get("allowed", True))
            if action and perms:
                allowed = action in perms
            decision = AccessDecision(
                exists=True,
                role=role,
                permissions=perms,
                allowed=allowed,
                expires_at=done_at + max(0.0, effective_ttl),
                stale_until=done_at + max(0.0, stale_ttl),
                degraded=False,
                pdp_unavailable=False,
            )
            if effective_ttl > 0 or stale_ttl > 0:
                _decision_cache[cache_key] = decision
            return decision

        if resp.status_code in (403, 404):
            # 403/404 es una respuesta válida de negocio del PDP: NO cuenta como fallo de red
            # y purga de inmediato tanto la caché fresca como la ventana stale (preserva S5).
            _circuit_breaker.record_success()
            _decision_cache.pop(cache_key, None)
            return AccessDecision(
                exists=False,
                role=None,
                permissions=frozenset(),
                allowed=False,
                expires_at=0.0,
                stale_until=0.0,
                degraded=False,
                pdp_unavailable=False,
            )

        log.warning(
            "Respuesta de error del PDP Colaboración para board %s (HTTP %s)",
            board_id,
            resp.status_code,
        )
        _circuit_breaker.record_failure()
    except Exception as exc:
        log.warning("Fallo consultando al PDP Colaboración en %s: %s", url, exc)
        _circuit_breaker.record_failure()
    finally:
        _bulkhead_in_flight = max(0, _bulkhead_in_flight - 1)

    return _degraded_or_fail_closed(cache_key, action, time.monotonic())


async def check_board_access(
    board_id: str,
    user_id: str,
    token: str | None = None,
    action: str | None = None,
) -> tuple[bool, str | None]:
    """Compatibilidad con llamadas `(exists, role_str)` en el PEP de Pizarra."""
    decision = await fetch_access_decision(board_id, user_id, token=token, action=action)
    if not decision.exists or decision.role is None:
        return False, None
    # Si action era None (consulta genérica sin acción de lectura explícita) y estamos en
    # degradación por caída del PDP, se reporta fallo cerrado salvo que se pida lectura explícita.
    if decision.degraded and action is None:
        return False, None
    return True, decision.role


async def notify_board_saved(board_id: str, metadata: dict[str, Any]) -> bool:
    """Notifica al servicio de Colaboración que el tablero ha sido guardado exitosamente."""
    if _circuit_breaker.state == CircuitState.OPEN:
        log.info(
            "Circuit Breaker OPEN: omitiendo notificación no crítica de metadata para board %s",
            board_id,
        )
        return False

    url = f"{COLABORACION_SERVICE_URL.rstrip('/')}/internal/boards/{board_id}/metadata"
    headers = {"Content-Type": "application/json", "X-Service-Token": INTERNAL_SERVICE_TOKEN}

    try:
        client = get_http_client()
        resp = await client.patch(
            url, json=metadata, headers=headers, timeout=CB_HTTP_TIMEOUT_SECONDS
        )
        if resp.is_success:
            log.info("Metadatos de guardado notificados a Colaboración para board %s", board_id)
            return True
        log.warning(
            "Fallo notificando metadatos a Colaboración para board %s: HTTP %s - %s",
            board_id,
            resp.status_code,
            resp.text,
        )
        return False
    except Exception as exc:
        log.warning("Error notificando guardado a Colaboración en %s: %s", url, exc)
        return False

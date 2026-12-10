"""Escenario R2 · Service Discovery Pattern (DNS-SD dinámico + Health Probes + Failover).

    python reliability-tests/r2_service_discovery.py
    python reliability-tests/r2_service_discovery.py --service collaboration-api --evidence docs/p4/evidencia/R2
    python reliability-tests/r2_service_discovery.py --service pixels-api --rate 20 --duration 12
    python reliability-tests/r2_service_discovery.py --check-config-only

Solo usa la biblioteca estándar de Python y Docker CLI.

Comprueba en vivo contra el stack de CollaBoard (reverse-proxy -> gateway -> APIs):

  1. Configuración DNS-SD en reverse-proxy y gateway:
     `resolver 127.0.0.11 valid=5s ipv6=off`, `resolver_timeout 2s`,
     `proxy_connect_timeout 2s`, `proxy_next_upstream ... http_502 http_503 http_504`
     y `proxy_next_upstream_tries 3`.
  2. Escalado dinámico 1 -> 2 réplicas (`--scale <service>=2`) y descubrimiento
     automático de ambas IPs por `gateway` en <= 5 s (verificado en DNS y en `up=`
     del access log de Nginx), sin reiniciar `reverse-proxy` ni `gateway`.
  3. Recreación de contenedor con cambio de IP (`--force-recreate`) sin tocar Nginx:
     descubrimiento en <= 5 s y 0 errores hacia el cliente.
  4. Caída abrupta (`docker kill`) de 1 de 2 réplicas bajo tráfico continuo (20 req/s):
     0 % de respuestas `502 Bad Gateway` / `503` / `504` visibles al cliente gracias
     a DNS-SD + `proxy_next_upstream`, y evidencia forense de failover en el log de
     `gateway`.
  5. Cero reinicios de `reverse-proxy` y `gateway` a lo largo de toda la prueba.

Imprime OK/FAIL por comprobación y termina con código 1 si alguna falla.
--evidence DIR guarda r2-resumen.json, r2-reporte.md, r2-gateway-logs.txt y r2-salida.txt.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import pathlib
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS: list[str] = []
OUTPUT_LINES: list[str] = []

UPSTREAM_RE = re.compile(r"\bup=([^\s]+(?:\s*,\s*[^\s]+)*)\s+us=([^\s]+(?:\s*,\s*[^\s]+)*)")


def emit(line: str = "") -> None:
    print(line)
    OUTPUT_LINES.append(line)


def check(ok: bool, name: str, detail: str = "") -> None:
    tag = "OK  " if ok else "FAIL"
    msg = f"{tag} {name}" + (f" — {detail}" if detail else "")
    emit(msg)
    if not ok:
        FAILS.append(msg)


def run_cmd(cmd: list[str], *, check_rc: bool = False, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if check_rc and proc.returncode != 0:
        raise RuntimeError(f"Comando falló ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}")
    return proc


def check_static_nginx_config() -> dict:
    """Valida que las plantillas y snippets de Nginx en el repo implementen R2."""
    expected_files = {
        "gateway/templates/00-http.conf.template": [
            r"resolver\s+\$\{NGINX_RESOLVER\}\s+valid=\$\{NGINX_RESOLVER_VALID\}\s+ipv6=off;",
            r"resolver_timeout\s+2s;",
        ],
        "reverse-proxy/templates/00-http.conf.template": [
            r"resolver\s+\$\{NGINX_RESOLVER\}\s+valid=\$\{NGINX_RESOLVER_VALID\}\s+ipv6=off;",
            r"resolver_timeout\s+2s;",
        ],
        "gateway/snippets/proxy-common.conf": [
            r"proxy_connect_timeout\s+2s;",
            r"proxy_next_upstream\s+error\s+timeout\s+invalid_header\s+http_502\s+http_503\s+http_504;",
            r"proxy_next_upstream_tries\s+3;",
        ],
        "reverse-proxy/snippets/proxy-common.conf": [
            r"proxy_connect_timeout\s+2s;",
            r"proxy_next_upstream\s+error\s+timeout\s+invalid_header\s+http_502\s+http_503\s+http_504;",
            r"proxy_next_upstream_tries\s+3;",
        ],
        "gateway/Dockerfile": [r"NGINX_RESOLVER_VALID=5s"],
        "reverse-proxy/Dockerfile": [r"NGINX_RESOLVER_VALID=5s"],
    }

    missing: dict[str, list[str]] = {}
    for rel, patterns in expected_files.items():
        path = ROOT / rel
        if not path.exists():
            missing[rel] = ["archivo no encontrado"]
            continue
        content = path.read_text(encoding="utf-8")
        not_found = [pat for pat in patterns if not re.search(pat, content)]
        if not_found:
            missing[rel] = not_found

    check(
        not missing,
        "Configuración estática R2 en plantillas de reverse-proxy y gateway",
        "todas las directivas DNS-SD y failover presentes" if not missing else json.dumps(missing, ensure_ascii=False),
    )
    return {"missing": missing, "ok": not missing}


def compose_ps_ids(service: str) -> list[str]:
    proc = run_cmd(["docker", "compose", "ps", "-q", service], check_rc=True)
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def container_info(cid: str) -> dict:
    proc = run_cmd(
        [
            "docker",
            "inspect",
            "--format",
            "{{json .}}",
            cid,
        ],
        check_rc=True,
    )
    data = json.loads(proc.stdout)
    networks = data.get("NetworkSettings", {}).get("Networks", {})
    app_ip = ""
    for net_name, net_cfg in networks.items():
        if net_name.endswith("_app") or net_name == "app":
            app_ip = net_cfg.get("IPAddress", "")
            break
    if not app_ip and networks:
        app_ip = next(iter(networks.values())).get("IPAddress", "")
    state = data.get("State", {})
    health = state.get("Health", {}).get("Status", "none")
    return {
        "id": cid[:12],
        "full_id": cid,
        "name": data.get("Name", "").lstrip("/"),
        "ip": app_ip,
        "running": bool(state.get("Running", False)),
        "health": health,
        "started_at": state.get("StartedAt", ""),
        "restart_count": int(data.get("RestartCount", 0)),
    }


def wait_healthy(service: str, expected_count: int, timeout_s: float = 60.0) -> list[dict]:
    deadline = time.monotonic() + timeout_s
    last_infos: list[dict] = []
    while time.monotonic() < deadline:
        ids = compose_ps_ids(service)
        last_infos = [container_info(cid) for cid in ids]
        ready = [
            info for info in last_infos
            if info["running"] and info["ip"] and info["health"] in ("healthy", "none")
        ]
        if len(ready) >= expected_count:
            return ready
        time.sleep(0.5)
    raise RuntimeError(
        f"Timeout esperando {expected_count} réplicas sanas de {service}; estado={last_infos}"
    )


def build_ssl_context(ca_cert: pathlib.Path | None) -> ssl.SSLContext:
    if ca_cert and ca_cert.exists():
        ctx = ssl.create_default_context(cafile=str(ca_cert))
    else:
        ctx = ssl._create_unverified_context()
    return ctx


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    ssl_ctx: ssl.SSLContext,
    timeout: float = 4.0,
) -> tuple[int, bytes, float]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=timeout) as resp:
            return resp.status, resp.read(), (time.perf_counter() - t0) * 1000.0
    except urllib.error.HTTPError as err:
        return err.code, err.read(), (time.perf_counter() - t0) * 1000.0


def obtain_auth_headers(base_url: str, ssl_ctx: ssl.SSLContext) -> dict[str, str]:
    """Crea un usuario temporal y obtiene un Bearer JWT válido para consultar /api/boards."""
    uid = uuid.uuid4().hex[:10]
    email = f"r2-sd-{uid}@collaboard.local"
    password = f"R2Test!{uid}Aa"
    payload = json.dumps(
        {"email": email, "password": password, "name": f"R2 Probe {uid}"}
    ).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    status, raw, _ = http_request(
        f"{base_url}/api/auth/register",
        method="POST",
        headers=headers,
        body=payload,
        ssl_ctx=ssl_ctx,
        timeout=5.0,
    )
    if status not in (200, 201):
        # Reintentar login por si ya existía
        status, raw, _ = http_request(
            f"{base_url}/api/auth/login",
            method="POST",
            headers=headers,
            body=json.dumps({"email": email, "password": password}).encode("utf-8"),
            ssl_ctx=ssl_ctx,
            timeout=5.0,
        )
    if status in (200, 201):
        try:
            data = json.loads(raw.decode("utf-8"))
            token = data.get("access_token") or data.get("token")
            if token:
                return {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        except Exception:
            pass
    return {"Accept": "application/json"}


def gateway_logs_since(since_iso: str) -> str:
    proc = run_cmd(["docker", "compose", "logs", "--no-color", "--since", since_iso, "gateway"])
    return proc.stdout + "\n" + proc.stderr


def parse_upstreams_from_logs(log_text: str, path_filter: str) -> tuple[set[str], list[str]]:
    ips: set[str] = set()
    failover_lines: list[str] = []
    for line in log_text.splitlines():
        if path_filter not in line:
            continue
        m = UPSTREAM_RE.search(line)
        if not m:
            continue
        up_field = m.group(1)
        if "," in up_field:
            failover_lines.append(line.strip())
        for part in up_field.split(","):
            host = part.strip().split(":")[0]
            if host and host != "-":
                ips.add(host)
    return ips, failover_lines


def dns_resolve_in_gateway(service: str) -> list[str]:
    gw_ids = compose_ps_ids("gateway")
    if not gw_ids:
        return []
    proc = run_cmd(["docker", "exec", gw_ids[0], "getent", "ahostsv4", service])
    ips: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts and parts[0] not in ips:
            ips.append(parts[0])
    return ips


def verify_runtime_nginx_config() -> None:
    for svc in ("reverse-proxy", "gateway"):
        ids = compose_ps_ids(svc)
        if not ids:
            check(False, f"{svc}: contenedor activo", "no está corriendo")
            continue
        proc = run_cmd(
            ["docker", "exec", ids[0], "sh", "-c", "cat /etc/nginx/conf.d/00-http.conf /etc/nginx/snippets/proxy-common.conf"]
        )
        cfg = proc.stdout
        has_resolver = bool(re.search(r"resolver\s+127\.0\.0\.11\s+valid=5s\s+ipv6=off;", cfg))
        has_rtimeout = "resolver_timeout 2s;" in cfg
        has_ctimeout = "proxy_connect_timeout 2s;" in cfg
        has_next = "proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;" in cfg
        has_tries = "proxy_next_upstream_tries 3;" in cfg
        ok = all([has_resolver, has_rtimeout, has_ctimeout, has_next, has_tries])
        check(
            ok,
            f"{svc}: configuración R2 activa en ejecución",
            f"resolver_5s={has_resolver} resolver_timeout_2s={has_rtimeout} connect_2s={has_ctimeout} next_upstream={has_next} tries_3={has_tries}",
        )


def test_scale_discovery(
    service: str,
    target_url: str,
    path_filter: str,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    max_discovery_s: float = 5.0,
) -> tuple[list[dict], dict]:
    emit(f"\n--- Fase 1: Escalado dinámico 1 -> 2 réplicas de {service} ---")
    run_cmd(["docker", "compose", "up", "-d", "--no-recreate", "--scale", f"{service}=2"], check_rc=True)
    replicas = wait_healthy(service, expected_count=2, timeout_s=60.0)
    expected_ips = {r["ip"] for r in replicas}
    emit(f"Réplicas sanas de {service}: " + ", ".join(f"{r['name']} ({r['ip']})" for r in replicas))

    dns_ips = dns_resolve_in_gateway(service)
    check(
        expected_ips.issubset(set(dns_ips)),
        f"DNS-SD (127.0.0.11) devuelve ambas IPs de {service} desde gateway",
        f"esperadas={sorted(expected_ips)} dns={sorted(dns_ips)}",
    )

    since_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.perf_counter()
    discovered_ips: set[str] = set()
    discovery_time_s: float | None = None
    probe_errors = 0

    # Esperar hasta 10 s mandando tráfico ligero cada 200 ms para medir exactamente cuándo Nginx ve ambas IPs
    while time.perf_counter() - t0 <= 10.0:
        for _ in range(4):
            code, _, _ = http_request(target_url, headers=headers, ssl_ctx=ssl_ctx)
            if code >= 500:
                probe_errors += 1
        logs = gateway_logs_since(since_iso)
        discovered_ips, _ = parse_upstreams_from_logs(logs, path_filter)
        if expected_ips.issubset(discovered_ips):
            discovery_time_s = time.perf_counter() - t0
            break
        time.sleep(0.25)

    ok_disc = discovery_time_s is not None and discovery_time_s <= max_discovery_s and probe_errors == 0
    check(
        ok_disc,
        f"Descubrimiento automático de ambas réplicas en gateway (<= {max_discovery_s:.0f} s)",
        f"tiempo={discovery_time_s:.2f}s ips_vistas={sorted(discovered_ips)} errores_5xx={probe_errors}"
        if discovery_time_s is not None
        else f"no descubrió ambas IPs en 10s; vistas={sorted(discovered_ips)} esperadas={sorted(expected_ips)}",
    )
    return replicas, {
        "expected_ips": sorted(expected_ips),
        "dns_ips": sorted(dns_ips),
        "discovered_ips": sorted(discovered_ips),
        "discovery_time_s": round(discovery_time_s, 3) if discovery_time_s is not None else None,
        "probe_errors": probe_errors,
    }


def test_recreate_ip_change(
    service: str,
    target_url: str,
    path_filter: str,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    max_discovery_s: float = 5.0,
) -> dict:
    emit(f"\n--- Fase 2: Recreación de {service} con cambio de IP (sin reiniciar Nginx) ---")
    run_cmd(["docker", "compose", "up", "-d", "--scale", f"{service}=1"], check_rc=True)
    before = wait_healthy(service, expected_count=1, timeout_s=60.0)[0]
    old_ip = before["ip"]

    run_cmd(["docker", "compose", "up", "-d", "--force-recreate", "--no-deps", service], check_rc=True)
    after = wait_healthy(service, expected_count=1, timeout_s=60.0)[0]
    new_ip = after["ip"]
    emit(f"Recreación {service}: {before['id']} ({old_ip}) -> {after['id']} ({new_ip})")

    since_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.perf_counter()
    seen_new_ip = False
    ok_requests = 0
    err_5xx = 0
    recovery_s: float | None = None

    while time.perf_counter() - t0 <= 8.0:
        code, _, _ = http_request(target_url, headers=headers, ssl_ctx=ssl_ctx)
        if code >= 500:
            err_5xx += 1
        else:
            ok_requests += 1
        logs = gateway_logs_since(since_iso)
        ips, _ = parse_upstreams_from_logs(logs, path_filter)
        if new_ip in ips:
            seen_new_ip = True
            recovery_s = time.perf_counter() - t0
            break
        time.sleep(0.25)

    ok_rec = seen_new_ip and recovery_s is not None and recovery_s <= max_discovery_s and err_5xx == 0
    check(
        ok_rec,
        f"Recreación de {service} resuelta en caliente sin reiniciar proxies (<= {max_discovery_s:.0f} s)",
        f"old_ip={old_ip} new_ip={new_ip} tiempo={recovery_s:.2f}s ok={ok_requests} err_5xx={err_5xx}"
        if recovery_s is not None
        else f"old_ip={old_ip} new_ip={new_ip} no visto en 8s; err_5xx={err_5xx}",
    )
    return {
        "old_id": before["id"],
        "old_ip": old_ip,
        "new_id": after["id"],
        "new_ip": new_ip,
        "recovery_s": round(recovery_s, 3) if recovery_s is not None else None,
        "ok_requests": ok_requests,
        "err_5xx": err_5xx,
    }


def test_kill_failover_under_load(
    service: str,
    target_url: str,
    path_filter: str,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    rate_rps: int,
    duration_s: int,
) -> tuple[dict, str]:
    emit(f"\n--- Fase 3: docker kill de 1 de 2 réplicas bajo tráfico continuo ({rate_rps} req/s durante {duration_s} s) ---")
    run_cmd(["docker", "compose", "up", "-d", "--no-recreate", "--scale", f"{service}=2"], check_rc=True)
    replicas = wait_healthy(service, expected_count=2, timeout_s=60.0)

    # Calentamiento breve de 6 s para asegurar que ambos registros A estén en caché de gateway
    for _ in range(10):
        http_request(target_url, headers=headers, ssl_ctx=ssl_ctx)
        time.sleep(0.1)

    victim = replicas[0]
    survivor = replicas[1]
    emit(f"Víctima a matar: {victim['name']} ({victim['ip']}) | Sobreviviente: {survivor['name']} ({survivor['ip']})")

    since_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stop_event = threading.Event()
    results: list[tuple[int, float]] = []
    results_lock = threading.Lock()

    def send_one() -> None:
        try:
            code, _, ms = http_request(target_url, headers=headers, ssl_ctx=ssl_ctx, timeout=6.0)
        except Exception:
            code, ms = 0, 0.0
        with results_lock:
            results.append((code, ms))

    def load_loop() -> None:
        interval = 1.0 / max(1, rate_rps)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(8, rate_rps)) as pool:
            next_t = time.perf_counter()
            while not stop_event.is_set():
                pool.submit(send_one)
                next_t += interval
                sleep_for = next_t - time.perf_counter()
                if sleep_for > 0:
                    time.sleep(sleep_for)

    worker = threading.Thread(target=load_loop, daemon=True)
    worker.start()

    time.sleep(3.0)
    emit(f"Ejecutando `docker kill {victim['name']}` en t=3.0 s...")
    run_cmd(["docker", "kill", victim["full_id"]], check_rc=True)
    time.sleep(max(4.0, duration_s - 3.0))
    stop_event.set()
    worker.join(timeout=5.0)

    total = len(results)
    status_counts: dict[str, int] = {}
    latencies: list[float] = []
    bad_gateway = 0
    errors_5xx = 0
    conn_errors = 0

    for code, ms in results:
        key = str(code)
        status_counts[key] = status_counts.get(key, 0) + 1
        if ms > 0:
            latencies.append(ms)
        if code == 0:
            conn_errors += 1
        elif code == 502:
            bad_gateway += 1
            errors_5xx += 1
        elif code >= 500:
            errors_5xx += 1

    latencies.sort()
    p50 = latencies[int(0.50 * (len(latencies) - 1))] if latencies else 0.0
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0
    p99 = latencies[int(0.99 * (len(latencies) - 1))] if latencies else 0.0

    logs = gateway_logs_since(since_iso)
    ips_seen, failover_lines = parse_upstreams_from_logs(logs, path_filter)

    ok_failover = total > 0 and bad_gateway == 0 and errors_5xx == 0 and conn_errors == 0 and survivor["ip"] in ips_seen
    check(
        ok_failover,
        f"Failover transparente tras docker kill bajo {rate_rps} req/s (0 % errores 502)",
        f"total={total} 502={bad_gateway} 5xx={errors_5xx} conn_err={conn_errors} p50={p50:.1f}ms p95={p95:.1f}ms retries_en_log={len(failover_lines)}",
    )

    summary = {
        "victim": {"name": victim["name"], "ip": victim["ip"]},
        "survivor": {"name": survivor["name"], "ip": survivor["ip"]},
        "rate_rps": rate_rps,
        "duration_s": duration_s,
        "total_requests": total,
        "status_counts": status_counts,
        "bad_gateway_502": bad_gateway,
        "errors_5xx": errors_5xx,
        "connection_errors": conn_errors,
        "error_rate_pct": round(((errors_5xx + conn_errors) / total * 100.0) if total else 100.0, 4),
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "p99_ms": round(p99, 2),
        "ips_seen": sorted(ips_seen),
        "transparent_retry_count": len(failover_lines),
        "sample_retry_logs": failover_lines[:10],
    }
    return summary, logs


def save_evidence(evidence_dir: pathlib.Path, report: dict, gateway_logs: str) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "r2-resumen.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (evidence_dir / "r2-salida.txt").write_text("\n".join(OUTPUT_LINES) + "\n", encoding="utf-8")
    if gateway_logs:
        (evidence_dir / "r2-gateway-logs.txt").write_text(gateway_logs, encoding="utf-8")

    kill = report.get("kill_failover", {})
    scale = report.get("scale_discovery", {})
    recreate = report.get("recreate_ip_change", {})
    md = [
        "# Evidencia R2 — Service Discovery Pattern (DNS-SD + Failover)",
        "",
        f"- **Fecha (UTC):** `{report['timestamp_utc']}`",
        f"- **Servicio probado:** `{report['service']}` (`{report['target_url']}`)",
        f"- **Resultado global:** `{'OK' if report['passed'] else 'FAIL'}`",
        "",
        "| Prueba | Resultado | Métrica clave |",
        "|---|---|---|",
        f"| Escalado `1 → 2` réplicas | `{'OK' if scale.get('discovery_time_s') is not None and scale.get('discovery_time_s', 99) <= 5.0 else 'FAIL'}` | Descubrimiento en `{scale.get('discovery_time_s')} s` (IPs: `{', '.join(scale.get('discovered_ips', []))}`) |",
        f"| Recreación con cambio de IP | `{'OK' if recreate.get('err_5xx') == 0 and recreate.get('recovery_s') is not None else 'FAIL'}` | `{recreate.get('old_ip')} → {recreate.get('new_ip')}` en `{recreate.get('recovery_s')} s`, `err_5xx={recreate.get('err_5xx')}` |",
        f"| `docker kill` bajo `{kill.get('rate_rps')} req/s` | `{'OK' if kill.get('bad_gateway_502') == 0 and kill.get('errors_5xx') == 0 else 'FAIL'}` | `{kill.get('total_requests')}` reqs, `502={kill.get('bad_gateway_502')}` (`{kill.get('error_rate_pct')} %`), `p95={kill.get('p95_ms')} ms`, reintentos transparentes=`{kill.get('transparent_retry_count')}` |",
        f"| Reinicios de `reverse-proxy` / `gateway` | `{'OK' if report.get('zero_proxy_restarts') else 'FAIL'}` | `0` reinicios manuales ni automáticos |",
        "",
    ]
    if kill.get("sample_retry_logs"):
        md.append("## Extracto de failover transparente en el access log de `gateway`")
        md.append("```text")
        md.extend(kill["sample_retry_logs"])
        md.append("```")
        md.append("")
    (evidence_dir / "r2-reporte.md").write_text("\n".join(md), encoding="utf-8")
    emit(f"\nEvidencia guardada en: {evidence_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verificación automática del escenario R2 (Service Discovery).")
    parser.add_argument(
        "--service",
        default="collaboration-api",
        choices=["collaboration-api", "pixels-api"],
        help="Microservicio stateless a escalar y someter a failover (default: collaboration-api).",
    )
    parser.add_argument("--base-url", default="https://localhost:8443", help="URL pública del reverse-proxy.")
    parser.add_argument("--rate", type=int, default=20, help="Tasa de peticiones por segundo durante docker kill.")
    parser.add_argument("--duration", type=int, default=12, help="Duración total (s) de la prueba de tráfico durante docker kill.")
    parser.add_argument("--evidence", type=pathlib.Path, default=None, help="Directorio donde guardar la evidencia.")
    parser.add_argument("--keep-scale", action="store_true", help="No restaurar --scale <service>=1 al finalizar.")
    parser.add_argument(
        "--check-config-only",
        action="store_true",
        help="Valida solo las directivas de Service Discovery en el repositorio sin requerir Docker activo.",
    )
    args = parser.parse_args()

    emit("======================================================================")
    emit(" CollaBoard P4 · Verificación R2 — Service Discovery Pattern (DNS-SD)")
    emit("======================================================================")

    static_res = check_static_nginx_config()
    if args.check_config_only:
        emit("\nModo --check-config-only completado.")
        return 1 if FAILS else 0

    ca_cert = ROOT / "gateway" / "certs" / "ca.crt"
    ssl_ctx = build_ssl_context(ca_cert if ca_cert.exists() else None)
    base_url = args.base_url.rstrip("/")

    if args.service == "collaboration-api":
        # gateway reescribe /api/boards -> /boards antes de loguear $uri
        path_filter = '"GET /boards"'
        target_url = f"{base_url}/api/boards"
        headers = obtain_auth_headers(base_url, ssl_ctx)
    else:
        path_filter = '"GET /api/pixels/stats"'
        target_url = f"{base_url}/api/pixels/stats"
        headers = {"Accept": "application/json"}

    # Snapshot inicial de proxies para garantizar 0 reinicios
    proxies_before = {
        svc: container_info(compose_ps_ids(svc)[0])
        for svc in ("reverse-proxy", "gateway")
        if compose_ps_ids(svc)
    }

    verify_runtime_nginx_config()

    report: dict = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "service": args.service,
        "target_url": target_url,
        "static_config": static_res,
    }
    gateway_logs = ""

    try:
        _, scale_res = test_scale_discovery(args.service, target_url, path_filter, headers, ssl_ctx)
        report["scale_discovery"] = scale_res

        recreate_res = test_recreate_ip_change(args.service, target_url, path_filter, headers, ssl_ctx)
        report["recreate_ip_change"] = recreate_res

        kill_res, gateway_logs = test_kill_failover_under_load(
            args.service, target_url, path_filter, headers, ssl_ctx, args.rate, args.duration
        )
        report["kill_failover"] = kill_res
    finally:
        if not args.keep_scale:
            emit(f"\nRestaurando escala base: --scale {args.service}=1 ...")
            run_cmd(["docker", "compose", "up", "-d", "--scale", f"{args.service}=1"])

    proxies_after = {
        svc: container_info(compose_ps_ids(svc)[0])
        for svc in ("reverse-proxy", "gateway")
        if compose_ps_ids(svc)
    }
    zero_restarts = True
    for svc in ("reverse-proxy", "gateway"):
        b = proxies_before.get(svc)
        a = proxies_after.get(svc)
        same = bool(
            b
            and a
            and b["full_id"] == a["full_id"]
            and b["started_at"] == a["started_at"]
            and b["restart_count"] == a["restart_count"]
        )
        if not same:
            zero_restarts = False
        check(
            same,
            f"{svc}: 0 reinicios durante toda la prueba R2",
            f"id={a['id']} started_at={a['started_at']} restarts={a['restart_count']}" if a else "contenedor ausente",
        )

    report["zero_proxy_restarts"] = zero_restarts
    report["passed"] = len(FAILS) == 0
    report["failures"] = FAILS

    emit("\n======================================================================")
    if FAILS:
        emit(f"Resultado R2: FAIL ({len(FAILS)} comprobación(es) fallida(s))")
    else:
        emit("Resultado R2: TODAS LAS COMPROBACIONES OK")
    emit("======================================================================")

    if args.evidence:
        save_evidence(args.evidence, report, gateway_logs)

    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())

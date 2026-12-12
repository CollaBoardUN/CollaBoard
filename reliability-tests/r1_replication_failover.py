#!/usr/bin/env python3
"""P4 R1 — preflight, replication and supervised failover; NO automatic split-brain risk.
Cristian Camilo García Palacios. Requires docker compose, the R1 overlay and .env.
"""
import argparse
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import urllib.request
import urllib.error
import re
import ssl

ROOT = Path(__file__).resolve().parents[1]
FILES = ["-f", "docker-compose.yml", "-f", "notifications-module/compose.gateway.yml",
         "-f", "r1/compose.replication.yml"]
EVIDENCE = ROOT / "docs/p4/evidencia/R1"


def run(args, *, check=True, timeout=45, input=None, env=None):
    p = subprocess.run(args, cwd=ROOT, input=input, text=True, capture_output=True, timeout=timeout, env=env)
    if check and p.returncode:
        raise RuntimeError(f"Comando falló ({p.returncode}): {' '.join(args[:6])}\n{p.stderr[-1200:]}")
    return p


def dc(*args, check=True, timeout=45):
    return run(["docker", "compose", *FILES, *args], check=check, timeout=timeout)


def service_id(name):
    value = dc("ps", "-q", name).stdout.strip()
    if not value:
        raise RuntimeError(f"Servicio {name} no está levantado. Comprueba Docker Compose.")
    return value.splitlines()[0]


def env_of(container):
    a = json.loads(run(["docker", "inspect", container]).stdout)[0]
    return dict(x.split("=", 1) for x in a["Config"]["Env"] if "=" in x)


def sql(container, query, *, check=True, timeout=25):
    e = env_of(container)
    user, database = e["POSTGRES_USER"], e["POSTGRES_DB"]
    return run(["docker", "exec", "-u", "postgres", container,
                "psql", "-X", "-v", "ON_ERROR_STOP=1", "-At", "-U", user,
                "-d", database, "-c", query], check=check, timeout=timeout)


def save(action, facts):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    doc = {"action": action, "when_utc": dt.datetime.now(dt.timezone.utc).isoformat(), **facts}
    dest = EVIDENCE / f"r1-{action}-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}.json"
    dest.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print("Evidencia:", dest.relative_to(ROOT))
    return doc


def cidr():
    a = json.loads(run(["docker", "inspect", service_id("board-db")]).stdout)[0]
    networks = a["NetworkSettings"]["Networks"]
    key = next((name for name in networks if name.endswith("_net-board")), None)
    if key is None:
        raise RuntimeError("No existe la red aislada _net-board; me niego a crear acceso de replicación abierto.")
    n = json.loads(run(["docker", "network", "inspect", key]).stdout)[0]
    for x in n.get("IPAM", {}).get("Config", []):
        if x.get("Subnet"):
            return str(ipaddress.ip_network(x["Subnet"], strict=False))
    raise RuntimeError("No pude verificar la subred de net-board.")


def require_lab_project():
    """Never edit or failover the default or shared team Compose deployment."""
    name = os.environ.get("COMPOSE_PROJECT_NAME", "")
    if not name.startswith("p4r1") or not re.fullmatch(r"[a-z0-9_-]{5,50}", name):
        raise RuntimeError(
            "R1 solo opera sobre un proyecto descartable. Configure, por ejemplo, "
            "COMPOSE_PROJECT_NAME=p4r1cristian; se bloquea la BD compartida."
        )


def must_be_healthy_standby(primary, standby):
    if sql(primary, "SELECT pg_is_in_recovery()", check=False).stdout.strip() != "f":
        raise RuntimeError("board-db no es un primario de escritura")
    if sql(standby, "SELECT pg_is_in_recovery()", check=False).stdout.strip() != "t":
        raise RuntimeError("board-db-replica no es un standby")


def sync_ready(primary, standby):
    must_be_healthy_standby(primary, standby)
    query = "SELECT state||'|'||sync_state FROM pg_stat_replication WHERE application_name='board_standby'"
    state = sql(primary, query).stdout.strip()
    commit = sql(primary, "SHOW synchronous_commit").stdout.strip()
    return state == "streaming|sync" and commit == "remote_apply", state, commit


def prepare_primary():
    require_lab_project()
    primary = service_id("board-db")
    e = env_of(primary)
    subnet = cidr()
    username = e["POSTGRES_USER"]
    # Security: user and subnet are validated, no SQL string interpolation of arbitrary strings.
    if not username.replace("_", "").isalnum():
        raise RuntimeError("POSTGRES_USER no es identificador seguro")
    line = f"host replication {username} {subnet} scram-sha-256"
    cmd = ["docker", "exec", "-u", "root", primary, "sh", "-c",
           'grep -Fqx "$1" "$PGDATA/pg_hba.conf" || printf "%s\\n" "$1" >> "$PGDATA/pg_hba.conf"',
           "sh", line]
    run(cmd)
    sql(primary, "SELECT pg_reload_conf()")
    info = sql(primary, "SHOW wal_level;").stdout.strip()
    if info != "replica":
        raise RuntimeError("wal_level no es replica; levanta el primario con el overlay R1.")
    save("prepare", {"result": "OK", "replication_cidr": subnet, "wal_level": info})
    print("OK: acceso WAL restringido a", subnet)


def start_standby():
    require_lab_project()
    # Primary is started first; pg_hba needs to be prepared before running basebackup.
    dc("up", "-d", "--no-deps", "board-db-replica", timeout=180)
    standby = service_id("board-db-replica")
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        p = sql(standby, "SELECT pg_is_in_recovery()", check=False)
        if p.returncode == 0 and p.stdout.strip() == "t":
            save("standby", {"result": "OK", "in_recovery": True})
            print("OK: standby conectado")
            return
        time.sleep(2)
    raise RuntimeError("La réplica no inició: docker compose logs board-db-replica")


def enable_sync():
    require_lab_project()
    primary, standby = service_id("board-db"), service_id("board-db-replica")
    if sql(standby, "SELECT pg_is_in_recovery()").stdout.strip() != "t":
        raise RuntimeError("La réplica no está en modo recuperación.")
    query = "SELECT application_name||'|'||state FROM pg_stat_replication"
    entries = sql(primary, query).stdout.splitlines()
    if "board_standby|streaming" not in entries:
        raise RuntimeError(f"No se observó WAL streaming de board_standby: {entries}")
    # Avoid enabling synchronous standby before replica exists: would block transactions.
    sql(primary, "ALTER SYSTEM SET synchronous_standby_names = 'FIRST 1 (board_standby)'")
    sql(primary, "ALTER SYSTEM SET synchronous_commit = 'remote_apply'")
    sql(primary, "SELECT pg_reload_conf()")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = sql(primary, "SELECT sync_state FROM pg_stat_replication WHERE application_name='board_standby'").stdout.strip()
        if state == "sync":
            break
        time.sleep(1)
    else:
        raise RuntimeError("Réplica no alcanzó sync_state='sync'")
    commit = sql(primary, "SHOW synchronous_commit").stdout.strip()
    if commit != "remote_apply":
        raise RuntimeError("synchronous_commit no es remote_apply")
    save("synchronous", {"result": "OK", "sync_state": "sync", "commit": commit})
    print("OK: RPO=0 condicionado a réplica sincronizada y commits confirmados")


def status():
    require_lab_project()
    primary, standby = service_id("board-db"), service_id("board-db-replica")
    ok, replica_state, commit = sync_ready(primary, standby)
    lag_query = "SELECT COALESCE(round(extract(epoch from replay_lag)*1000)::text, 'n/a') FROM pg_stat_replication WHERE application_name='board_standby'"
    lag = sql(primary, lag_query, check=False).stdout.strip() or "n/a"
    values = {"result": "OK" if ok else "FAIL", "standby_state": replica_state,
              "synchronous_commit": commit, "sample_replay_lag_ms": lag,
              "lag_note": "n/a significa sin observación (no equivale a 0 ms)",
              "rpo_measured": False, "rto_measured": False}
    print(json.dumps(values, indent=2))
    save("status", values)
    if not ok:
        raise RuntimeError("R1 no está listo para una prueba RPO=0 (FAIL)")


def api_request(method, path, body=None, *, jwt=None):
    """Solicitud REST autenticada por TLS válido. Nunca imprime JWT ni lo persiste."""
    jwt = jwt or os.environ.get("R1_JWT")
    base = os.environ.get("R1_BASE_URL", "https://localhost:8443").rstrip("/")
    headers = {"Authorization": "Bearer " + jwt} if jwt else {}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        # urllib usa por defecto el trust store (SSL_CERT_FILE permite CA de desarrollo).
        cert = ROOT / "gateway/certs/ca.crt"
        context = ssl.create_default_context(cafile=str(cert)) if base.startswith("https://") and cert.exists() else ssl.create_default_context()
        with urllib.request.urlopen(request, timeout=3, context=context) as response:
            raw = response.read()
            try:
                content = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                content = {}
            return response.status, content
    except urllib.error.HTTPError as ex:
        try:
            return ex.code, json.loads(ex.read() or b"{}")
        except (ValueError, UnicodeError):
            return ex.code, {}
    except (OSError, urllib.error.URLError):
        return None, {}


def api_test_token():
    """Create a disposable account so API failover tests require no manual JWT."""
    existing = os.environ.get("R1_JWT", "")
    if existing:
        return existing
    nonce = uuid.uuid4().hex
    password = "R1-lab-" + uuid.uuid4().hex + "!x"
    body = {"name": "R1 Tester", "email": f"r1-{nonce}@example.com",
            "password": password, "confirm_password": password}
    status_code, user = api_request("POST", "/api/auth/register", body)
    token = user.get("access_token") if isinstance(user, dict) else None
    if status_code != 201 or not token:
        raise RuntimeError(f"Registro automático R1 no disponible (HTTP {status_code}). "
                           "Puede utilizarse R1_JWT de laboratorio.")
    return token


def s4_regression():
    """Execute the actual S4 P3 contract against this P4 deployment, with evidence."""
    require_lab_project()
    env = os.environ.copy()
    env.setdefault("BASE_URL", "https://localhost:8443")
    cert = ROOT / "gateway/certs/ca.crt"
    if cert.exists() and not env.get("NODE_EXTRA_CA_CERTS"):
        env["NODE_EXTRA_CA_CERTS"] = str(cert)
    result = run(["node", str(ROOT / "security-tests/s4_sesion.mjs")], check=False,
                 timeout=120, env=env)
    output = result.stdout + "\n" + result.stderr
    # P3 contract currently contains 10 positive verifications.
    passed = sum(x.startswith("OK ") for x in output.splitlines())
    failed = sum(x.startswith("FAIL ") for x in output.splitlines())
    success = result.returncode == 0 and passed == 10 and failed == 0 and "10/10 verificaciones correctas." in output
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "s4-regresion-salida.txt").write_text(output)
    save("s4-regression", {"result": "OK" if success else "FAIL", "passed": passed,
                           "failed": failed, "exit_code": result.returncode,
                           "base_url": env["BASE_URL"]})
    print(f"{'OK' if success else 'FAIL'} S4: {passed}/10, failed={failed} (evidencia guardada)")
    if not success:
        raise RuntimeError("La regresión S4 no pasó: revisar s4-regresion-salida.txt")



def baseline_outage():
    """Reproduce P3 single-primary SPOF without a standby; restores the primary.

    This is a disposable demonstration. It cannot be confused with R1 failover.
    """
    require_lab_project()
    if dc("ps", "-q", "board-db-replica", check=False).stdout.strip():
        raise RuntimeError("Ejecute baseline ANTES de levantar la réplica R1")
    primary = service_id("board-db")
    if sql(primary, "SELECT pg_is_in_recovery()").stdout.strip() != "f":
        raise RuntimeError("No hay primario válido para el baseline")
    token = "baseline-" + uuid.uuid4().hex
    sql(primary, "CREATE TABLE IF NOT EXISTS _r1_probe (probe_id text PRIMARY KEY, created_at timestamptz DEFAULT now())")
    sql(primary, f"INSERT INTO _r1_probe(probe_id) VALUES ('{token}')")
    print("Baseline R1: deteniendo la UNICA base primaria del laboratorio...")
    t0 = time.monotonic()
    dc("stop", "-t", "0", "board-db", timeout=45)
    running = json.loads(run(["docker", "inspect", primary]).stdout)[0]["State"]["Running"]
    if running:
        raise RuntimeError("El primario no se detuvo")
    probe = sql(primary, "SELECT 1", check=False, timeout=5)
    outage = probe.returncode != 0
    # Deliberately keep a short observable outage; no other DB can answer writes.
    time.sleep(2)
    dc("up", "-d", "board-db", timeout=90)
    deadline = time.monotonic() + 50
    recovered = False
    while time.monotonic() < deadline:
        check = sql(primary, f"SELECT count(*) FROM _r1_probe WHERE probe_id='{token}'", check=False, timeout=5)
        if check.returncode == 0 and check.stdout.strip() == "1":
            recovered = True
            break
        time.sleep(1)
    facts = {"result": "OK" if outage and recovered else "FAIL",
             "baseline_without_replication": True, "outage_observed": outage,
             "manual_reactivation_required": True, "recovered_after_restart": recovered,
             "seconds_to_restart_and_read": round(time.monotonic() - t0, 3),
             "note": "Baseline = SPOF. No corresponde a RTO de failover R1."}
    save("baseline", facts)
    print(json.dumps(facts, ensure_ascii=False, indent=2))
    if facts["result"] != "OK":
        raise RuntimeError("No se logró reproducir el baseline")


def failover(*, api=False):
    require_lab_project()
    primary, standby = service_id("board-db"), service_id("board-db-replica")
    if sql(standby, "SELECT pg_is_in_recovery()").stdout.strip() != "t":
        raise RuntimeError("La réplica ya fue promovida; no repetir sin reconstruir un banco limpio.")
    ready, sync, mode = sync_ready(primary, standby)
    if not ready:
        raise RuntimeError("No puedo afirmar RPO=0 sin sync_state=sync y synchronous_commit=remote_apply.")
    token = "r1-" + uuid.uuid4().hex
    sql(primary, "CREATE TABLE IF NOT EXISTS _r1_probe (probe_id text PRIMARY KEY, created_at timestamptz DEFAULT now())")
    sql(primary, f"INSERT INTO _r1_probe(probe_id) VALUES ('{token}')")
    # Verificar por REST antes de inyectar la caída (si se exige RTO de API).
    # La prueba usa un nombre efímero: crear tableros solo en laboratorio descartable.
    baseline_board_id = None
    if api:
        jwt = api_test_token()
        response_code, created_board = api_request("POST", "/api/boards", {"name": "R1-before-" + token[:12]}, jwt=jwt)
        baseline_board_id = created_board.get("id") if isinstance(created_board, dict) else None
        if response_code != 201 or not baseline_board_id:
            raise RuntimeError("Antes del fallo POST /api/boards no devolvió 201 e id; revisar JWT/CA/gateway.")
        response_code, _ = api_request("GET", "/api/boards/" + str(baseline_board_id), jwt=jwt)
        if response_code != 200:
            raise RuntimeError("El tablero de prueba no pudo leerse antes del fallo (GET 200).")
    print("Cortando primario, verificando fencing mediante 'docker compose stop'...")
    t0 = time.monotonic()
    dc("stop", "-t", "0", "board-db", timeout=45)
    primary_state = json.loads(run(["docker", "inspect", primary]).stdout)[0]["State"]["Running"]
    if primary_state:
        raise RuntimeError("El primario sigue activo: promoción BLOQUEADA para evitar split-brain")
    promoted = sql(standby, "SELECT pg_promote(wait => true, wait_seconds => 10)")
    if promoted.stdout.strip() != "t":
        raise RuntimeError("PostgreSQL no confirmó promoción")
    rto_sql = None
    rto_api = None
    existing = False
    writable = False
    api_old_board_readable = False
    api_new_board_created = False
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        p = sql(standby, f"SELECT count(*) FROM _r1_probe WHERE probe_id='{token}'", check=False, timeout=8)
        if p.returncode == 0 and p.stdout.strip() == "1":
            existing = True
            if rto_sql is None:
                rto_sql = round(time.monotonic() - t0, 3)
            q = sql(standby, "INSERT INTO _r1_probe(probe_id) VALUES ('" + token + "-post')", check=False)
            writable = q.returncode == 0
        if api and rto_api is None:
            status_get, _ = api_request("GET", "/api/boards/" + str(baseline_board_id), jwt=jwt)
            if status_get == 200:
                api_old_board_readable = True
                status_post, result_post = api_request("POST", "/api/boards", {"name": "R1-after-" + token[:12]}, jwt=jwt)
                if status_post == 201 and isinstance(result_post, dict) and result_post.get("id"):
                    api_new_board_created = True
                    rto_api = round(time.monotonic() - t0, 3)
        if existing and writable and (not api or (api_old_board_readable and api_new_board_created)):
            break
        time.sleep(0.5)
    facts = {"rpo_confirmed_rows_lost": 0 if existing else None, "record_preserved": existing,
             "write_after_promotion": writable, "rto_sql_seconds": rto_sql,
             "rto_api_seconds": rto_api if api else None, "api_measured": api,
             "api_pre_failover_board_preserved": api_old_board_readable if api else None,
             "api_post_failover_board_created": api_new_board_created if api else None,
             "rto_api_goal_seconds": 15, "rto_api_goal_met": rto_api <= 15 if rto_api is not None else None,
             "primary_stopped": True, "promoted": True,
             "WARNING": "No reiniciar board-db antiguo: requiere pg_rewind/reseed y fencing"}
    passed_data = existing and writable
    passed_api = (api_old_board_readable and api_new_board_created) if api else None
    passed_rto = rto_api is not None and rto_api <= 15 if api else None
    facts["result"] = "OK" if passed_data and (not api or (passed_api and passed_rto)) else "FAIL"
    facts["rpo_confirmed_rows_lost"] = 0 if existing else None
    facts["rto_goal_evaluated"] = api
    facts["rto_goal_met"] = passed_rto
    facts["verification_mode"] = "API_GET_POST_SQL" if api else "SOLO_SQL"
    facts["api_test_account"] = "descartable-autogenerada" if api else None
    save("failover", facts)
    print(json.dumps(facts, indent=2, ensure_ascii=False))
    if facts["result"] != "OK":
        raise RuntimeError("Verificación post-fallo incompleta; revisar evidencia.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["baseline", "prepare-primary", "start-standby", "enable-sync", "status", "failover", "s4"])
    parser.add_argument("--lab-only", action="store_true", help="Autorizo detener el primario EN UN LABORATORIO DESCARTABLE")
    parser.add_argument("--api", action="store_true", help="Medir GET 200 y POST 201, creando usuario de prueba salvo R1_JWT")
    args = parser.parse_args()
    try:
        if args.action == "baseline":
            if not args.lab_only:
                parser.error("baseline detiene board-db y exige --lab-only")
            baseline_outage()
        elif args.action == "prepare-primary": prepare_primary()
        elif args.action == "start-standby": start_standby()
        elif args.action == "enable-sync": enable_sync()
        elif args.action == "status": status()
        elif args.action == "s4": s4_regression()
        elif args.action == "failover":
            if not args.lab_only:
                parser.error("El fallo modifica la BD y exige --lab-only; use datos descartables")
            failover(api=args.api)
    except Exception as ex:
        print("FAIL:", ex, file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()

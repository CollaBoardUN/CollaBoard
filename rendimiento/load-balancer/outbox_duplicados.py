"""P4 · P1: 0 eventos duplicados en el outbox con N réplicas de collaboration-api.

Sobre el stack real (proyecto p4lb, entrada por el reverse-proxy en https://localhost:8443):
  1. Un propietario crea B tableros y K invitados aceptan la invitación de cada uno
     en paralelo -> B*K eventos `invite.accepted` hacia notification-api.
  2. El propietario borra los B tableros en paralelo -> 2*B limpiezas (Canvas y Chat).
  3. Espera a que el outbox se vacíe y cuenta, en los logs de TODAS las réplicas, las
     líneas `outbox delivery event_id=...`: cada evento debe entregarse una sola vez.
  4. Comprueba que los B tableros terminan en `deleted` (cierre del borrado coordinado).

Uso (desde la raíz del repo, stack levantado con --scale collaboration-api=3):
    python rendimiento/load-balancer/outbox_duplicados.py
Imprime OK/FAIL y guarda docs/p4/evidencia/P1/outbox-duplicados.json.
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker",
    "compose",
    "-p",
    "p4lb",
    "--env-file",
    ".env.example",
    "-f",
    "docker-compose.yml",
    "-f",
    "notifications-module/compose.gateway.yml",
    "-f",
    "rendimiento/load-balancer/compose.override.yml",
]
PASSWORD = "Outbox-P4-Balanceo-2026!"
DELIVERY_RE = re.compile(
    r"outbox delivery event_id=(\S+) kind=(\S+) status=(\d{3}) replica=(\S+)"
)
DELIVERED = {"notification.event": {200, 201, 202, 204, 409}}
DELIVERED_CLEANUP = {200, 202, 204, 404}


def sh(args: list[str]) -> str:
    res = subprocess.run(
        args, cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True
    )
    if res.returncode != 0:
        raise RuntimeError(f"falló {' '.join(args)}: {res.stderr}")
    return res.stdout


class Api:
    def __init__(self, base: str, ca: Path) -> None:
        self.base = base.rstrip("/")
        self.ctx = ssl.create_default_context(cafile=str(ca))

    def call(self, method: str, path: str, token: str | None = None, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=30) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace")

    def session(self, email: str, name: str) -> str:
        body = {"name": name, "email": email, "password": PASSWORD, "confirm_password": PASSWORD}
        status, data = self.call("POST", "/api/auth/register", body=body)
        if status not in (200, 201):
            status, data = self.call(
                "POST", "/api/auth/login", body={"email": email, "password": PASSWORD}
            )
        if status != 200 and status != 201:
            raise RuntimeError(f"sesión {email}: HTTP {status} {data}")
        return data["access_token"]


def env_value(key: str) -> str:
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    raise KeyError(key)


def psql(sql: str) -> list[list[str]]:
    out = sh(
        [
            *COMPOSE,
            "exec",
            "-T",
            "board-db",
            "psql",
            "-U",
            env_value("BOARD_DB_USER"),
            "-d",
            env_value("BOARD_DB_NAME"),
            "-At",
            "-F",
            "|",
            "-c",
            sql,
        ]
    )
    return [line.split("|") for line in out.splitlines() if line.strip()]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://localhost:8443")
    ap.add_argument("--tableros", type=int, default=30)
    ap.add_argument("--invitados", type=int, default=4)
    ap.add_argument("--hilos", type=int, default=24)
    ap.add_argument("--espera", type=float, default=180.0, help="máx. segundos de drenado")
    ap.add_argument("--salida", default="docs/p4/evidencia/P1/outbox-duplicados.json")
    args = ap.parse_args()

    api = Api(args.base, ROOT / "gateway" / "certs" / "ca.crt")
    run = uuid.uuid4().hex[:8]
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    replicas = sorted(
        line.strip()
        for line in sh([*COMPOSE, "ps", "collaboration-api", "--format", "{{.Name}}"]).splitlines()
        if line.strip()
    )
    print(f"Réplicas de collaboration-api: {len(replicas)} {replicas}")

    owner = api.session(f"outbox-{run}-owner@collaboard.test", "Outbox Owner")
    guests = [
        api.session(f"outbox-{run}-g{i}@collaboard.test", f"Outbox Invitado {i}")
        for i in range(args.invitados)
    ]

    boards = []
    for b in range(args.tableros):
        status, data = api.call("POST", "/api/boards", owner, {"name": f"Outbox {run} {b}"})
        assert status == 201, (status, data)
        status, inv = api.call("POST", f"/api/boards/{data['id']}/invite", owner, {"role": "editor"})
        assert status in (200, 201), (status, inv)
        boards.append((data["id"], inv["token"]))
    board_ids = [b for b, _ in boards]

    def accept(job):
        token, guest = job
        return api.call("POST", f"/api/invites/{token}/accept", guest)[0]

    jobs = [(tok, g) for _, tok in boards for g in guests]
    with ThreadPoolExecutor(args.hilos) as pool:
        accepted = Counter(pool.map(accept, jobs))
    print(f"Invitaciones aceptadas: {dict(accepted)} (esperado {len(jobs)} x 200)")

    with ThreadPoolExecutor(args.hilos) as pool:
        deleted = Counter(
            pool.map(lambda b: api.call("DELETE", f"/api/boards/{b}", owner)[0], board_ids)
        )
    print(f"Borrados: {dict(deleted)} (esperado {len(board_ids)} x 204)")

    in_list = ",".join(f"'{b}'" for b in board_ids)
    t0 = time.monotonic()
    while True:
        rows = psql(
            f"SELECT status, count(*) FROM outbox_events WHERE board_id IN ({in_list}) "
            "GROUP BY status"
        )
        by_status = {s: int(c) for s, c in rows}
        if by_status.get("pending", 0) == 0 or time.monotonic() - t0 > args.espera:
            break
        time.sleep(2)
    drain_s = round(time.monotonic() - t0, 1)
    events = {
        row[0]: row[1]
        for row in psql(f"SELECT event_id, kind FROM outbox_events WHERE board_id IN ({in_list})")
    }
    board_status = Counter(
        row[0] for row in psql(f"SELECT status FROM boards WHERE id IN ({in_list})")
    )
    time.sleep(2)

    deliveries: Counter[str] = Counter()
    per_replica: Counter[str] = Counter()
    for name in replicas:
        logs = subprocess.run(
            ["docker", "logs", "--since", since, name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for m in DELIVERY_RE.finditer(logs.stdout + logs.stderr):
            event_id, kind, code, _ = m.groups()
            if event_id not in events:
                continue
            ok = DELIVERED.get(kind, DELIVERED_CLEANUP)
            if int(code) in ok:
                deliveries[event_id] += 1
                per_replica[name] += 1

    duplicated = {e: c for e, c in deliveries.items() if c > 1}
    missing = sorted(set(events) - set(deliveries))
    expected_events = len(jobs) + 2 * len(board_ids)
    result = {
        "fecha": since,
        "replicas": replicas,
        "tableros": len(board_ids),
        "invitados": len(guests),
        "eventos_esperados": expected_events,
        "eventos_en_outbox": len(events),
        "outbox_por_estado": by_status,
        "entregas_exitosas": sum(deliveries.values()),
        "eventos_entregados": len(deliveries),
        "eventos_duplicados": len(duplicated),
        "eventos_sin_entregar": len(missing),
        "entregas_por_replica": dict(sorted(per_replica.items())),
        "tableros_por_estado": dict(board_status),
        "drenado_s": drain_s,
    }
    ok = (
        len(events) == expected_events
        and not duplicated
        and not missing
        and board_status.get("deleted", 0) == len(board_ids)
    )
    result["resultado"] = "OK" if ok else "FAIL"
    out = ROOT / args.salida
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(
        f"{result['resultado']}: {len(events)} eventos, {sum(deliveries.values())} entregas, "
        f"{len(duplicated)} duplicados, {len(missing)} sin entregar, "
        f"{board_status.get('deleted', 0)}/{len(board_ids)} tableros 'deleted'"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""P4 · Regresión de seguridad: los 5 escenarios del P3 (S1–S5) sobre la arquitectura del P4.

El enunciado del P4 exige que los escenarios de seguridad del P3 se cumplan de nuevo
tras el rediseño para confiabilidad. Este script levanta el stack con la configuración
normal (sin el banco de rendimiento, que relaja los límites de tasa) y con
collaboration-api escalado a N réplicas tras el balanceador, corre los 5 scripts y
resume el resultado:

    S1 Secure Channel        security-tests/s1_tls.py            (Python, Docker)
    S2 Reverse Proxy         security-tests/s2_proxy.mjs         (Node >= 22, Docker)
    S3 Network Segmentation  security-tests/s3_segmentacion.py   (Python, Docker)
    S4 Sesión JWT/refresh    security-tests/s4_sesion.mjs        (Node >= 22)
    S5 RBAC + Authorizer     security-tests/s5_rbac.py           (Python >= 3.11; si el
                             Python local no sirve, corre en un contenedor python:3.12)

S3 se corre con la topología que esté levantada (--topologia auto): `p3` con el
Compose normal, `r3` si están los nodos de MongoDB de R3 y `p4` si además está la
réplica de board-db de R1 (arquitectura completa del P4: r1/compose.replication.yml +
docker-compose.r3.yml). Así los nodos nuevos entran en la matriz de S3 en vez de
aparecer como miembros desconocidos de net-board / net-mongo.

Orden igual al de la CI: S2 va al final porque su ráfaga agota unos segundos la zona
de límite del reverse-proxy.

Uso (desde la raíz del repo, con Docker y Node 22):
    python scripts/verify_p4_security.py --levantar            # levanta, prueba y deja arriba
    python scripts/verify_p4_security.py --levantar --bajar    # y al final lo baja (down -v)
    python scripts/verify_p4_security.py --solo s1,s4          # contra un stack ya levantado

Evidencia en docs/p4/evidencia/seguridad/ (resumen.md, resumen.json y la salida de
cada script). Termina con código 1 si algún escenario falla.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
RESULT_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?(OK|FAIL)\b", re.MULTILINE)


def s5_command(evidence: Path) -> tuple[list[str], dict[str, str]]:
    rel = evidence.relative_to(ROOT).as_posix()
    if sys.version_info >= (3, 11):
        try:
            import fastapi  # noqa: F401
            import httpx  # noqa: F401
            import jwt  # noqa: F401
            import sqlalchemy  # noqa: F401

            return [PY, "security-tests/s5_rbac.py", "--mode", "inprocess", "--evidence", rel], {}
        except ImportError:
            pass
    # Mismo entorno que el job rbac-s5 de la CI.
    script = (
        "pip install -q --disable-pip-version-check -r colaboracion-module/requirements-dev.txt "
        "-r pizarra-module/pizarra-backend/requirements-dev.txt >/dev/null && "
        f"python security-tests/s5_rbac.py --mode inprocess --evidence {rel}"
    )
    cmd = [
        "docker", "run", "--rm", "-v", f"{ROOT}:/repo", "-w", "/repo",
        "python:3.12-slim", "sh", "-c", script,
    ]
    return cmd, {"MSYS_NO_PATHCONV": "1"}


def scenarios(base: str, http: str, project: str, evidence: Path, topologia: str = "p3") -> list[dict]:
    ca = "gateway/certs/ca.crt"
    s5_cmd, s5_env = s5_command(evidence / "s5")
    return [
        {
            "id": "S5",
            "nombre": "RBAC + Authorizer (PDP/PEP)",
            "cmd": s5_cmd,
            "env": s5_env,
            "stack": False,
        },
        {
            "id": "S1",
            "nombre": "Secure Channel (TLS 1.3, HSTS, captura sin secretos)",
            "cmd": [PY, "security-tests/s1_tls.py", "--base", base, "--http", http, "--ca", ca,
                    "--evidence", (evidence / "s1").relative_to(ROOT).as_posix()],
            "env": {},
            "stack": True,
        },
        {
            "id": "S3",
            "nombre": "Network Segmentation (zonas y egreso)",
            "cmd": [PY, "security-tests/s3_segmentacion.py", "--project", project,
                    "--topologia", topologia,
                    "--evidence", (evidence / "s3").relative_to(ROOT).as_posix()],
            "env": {},
            "stack": True,
        },
        {
            "id": "S4",
            "nombre": "Sesión JWT y refresh rotatorio",
            "cmd": ["node", "security-tests/s4_sesion.mjs"],
            "env": {"BASE_URL": base, "NODE_EXTRA_CA_CERTS": str(ROOT / ca)},
            "stack": True,
        },
        {
            "id": "S2",
            "nombre": "Reverse Proxy endurecido (catálogo de ataques al borde)",
            "cmd": ["node", "security-tests/s2_proxy.mjs", "--target", base, "--ca", ca,
                    "--json", (evidence / "s2" / "s2-proxy.json").relative_to(ROOT).as_posix()],
            "env": {},
            "stack": True,
        },
    ]


def compose(project: str, *args: str, check: bool = True) -> str:
    res = subprocess.run(
        ["docker", "compose", "-p", project, *args],
        cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True,
    )
    if check and res.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} falló:\n{res.stdout}{res.stderr}")
    return res.stdout


def git_head() -> str:
    res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True,
                         capture_output=True)
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT, text=True,
                            capture_output=True)
    return f"{branch.stdout.strip()}@{res.stdout.strip()}"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    # Proyecto propio: no toca los volúmenes del stack de desarrollo (colaboard_*).
    ap.add_argument("--project", default="p4sec",
                    help="proyecto de Docker Compose (default: p4sec)")
    ap.add_argument("--replicas", type=int, default=3, help="réplicas de collaboration-api")
    ap.add_argument("--base", default="https://localhost:8443")
    ap.add_argument("--http", default="http://localhost:8088")
    ap.add_argument("--levantar", action="store_true", help="levanta el stack antes de probar")
    ap.add_argument("--bajar", action="store_true", help="docker compose down -v al terminar")
    ap.add_argument("--solo", default="", help="ids separados por coma, p. ej. s1,s4")
    ap.add_argument("--evidence", default="docs/p4/evidencia/seguridad")
    ap.add_argument("--topologia", choices=("auto", "p3", "r3", "p4"), default="auto",
                    help="topología para S3 (default auto: según los servicios levantados)")
    args = ap.parse_args()

    evidence = (ROOT / args.evidence).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    selected = {s.strip().upper() for s in args.solo.split(",") if s.strip()}
    todo = [s for s in scenarios(args.base, args.http, args.project, evidence)
            if not selected or s["id"] in selected]

    if shutil.which("node") is None and any(s["cmd"][0] == "node" for s in todo):
        raise SystemExit("Falta Node >= 22 en el PATH (S2 y S4)")

    if args.levantar:
        print(f"Levantando el stack ({args.project}) con collaboration-api x{args.replicas}...",
              flush=True)
        compose(args.project, "up", "-d", "--build", "--wait", "--wait-timeout", "900",
                "--scale", f"collaboration-api={args.replicas}")
        time.sleep(12)  # el resolver del gateway renueva el DNS cada 10 s

    replicas = [line for line in compose(args.project, "ps", "collaboration-api", "--format",
                                         "{{.Name}}", check=False).splitlines() if line.strip()]
    print(f"collaboration-api: {len(replicas)} réplica(s) {replicas}", flush=True)
    if any(s["stack"] for s in todo) and not replicas:
        raise SystemExit("El stack no está levantado: usa --levantar")

    topologia = args.topologia
    if topologia == "auto":
        running = set(compose(args.project, "ps", "--services", "--status", "running",
                              check=False).split())
        r1 = "board-db-replica" in running
        r3 = {"mongo-node-2", "mongo-node-3"} <= running
        topologia = "p4" if (r1 and r3) else "r3" if r3 else "p3"
        if r1 and not r3:
            print("Aviso: R1 sin R3 no tiene topología propia en S3; board-db-replica "
                  "aparecerá como miembro no esperado de net-board.", flush=True)
    print(f"Topología para S3: {topologia}", flush=True)
    todo = [s for s in scenarios(args.base, args.http, args.project, evidence, topologia)
            if not selected or s["id"] in selected]

    env_base = {**os.environ, "COMPOSE_PROJECT_NAME": args.project, "PYTHONIOENCODING": "utf-8"}
    results = []
    for sc in todo:
        print(f"\n=== {sc['id']} · {sc['nombre']}", flush=True)
        t0 = time.monotonic()
        proc = subprocess.run(
            sc["cmd"], cwd=ROOT, env={**env_base, **sc["env"]}, text=True,
            encoding="utf-8", errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        seconds = round(time.monotonic() - t0, 1)
        out = proc.stdout or ""
        (evidence / f"{sc['id'].lower()}-salida.txt").write_text(out, encoding="utf-8")
        marks = RESULT_RE.findall(out)
        row = {
            "id": sc["id"],
            "nombre": sc["nombre"],
            "comando": " ".join(sc["cmd"][:2]) if sc["cmd"][0] != "docker" else sc["cmd"][-1][-80:],
            "codigo_salida": proc.returncode,
            "ok": marks.count("OK"),
            "fail": marks.count("FAIL"),
            "segundos": seconds,
            "resultado": "OK" if proc.returncode == 0 and "FAIL" not in marks else "FAIL",
        }
        results.append(row)
        tail = "\n".join(out.strip().splitlines()[-4:])
        print(tail, flush=True)
        print(f"--> {row['resultado']} ({row['ok']} OK, {row['fail']} FAIL, {seconds} s)",
              flush=True)

    summary = {
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "codigo": git_head(),
        "proyecto": args.project,
        "replicas_collaboration_api": len(replicas),
        "topologia_s3": topologia,
        "escenarios": results,
        "resultado": "OK" if results and all(r["resultado"] == "OK" for r in results) else "FAIL",
    }
    (evidence / "resumen.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lines = [
        f"Regresión de seguridad P3 → P4 · {summary['fecha']} · `{summary['codigo']}` · "
        f"collaboration-api ×{summary['replicas_collaboration_api']} · topología S3 `{topologia}`",
        "",
        "| Escenario | Comprobación | OK | FAIL | Duración (s) | Resultado |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {r['id']} | {r['nombre']} | {r['ok']} | {r['fail']} | {r['segundos']} | {r['resultado']} |"
        for r in results
    ]
    (evidence / "resumen.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n" + "\n".join(lines))

    if args.bajar:
        compose(args.project, "down", "-v", check=False)
    return 0 if summary["resultado"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())

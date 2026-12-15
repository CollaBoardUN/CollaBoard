"""Campaña P4 · P1 Load Balancer: N = 1, 2, 3 réplicas de collaboration-api.

Para cada N escala el servicio, calienta y corre k6 (lb_boards.js) en cada nivel de
VUs. Mientras corre k6 muestrea `docker stats` (CPU de cada réplica, collaboration-lb,
gateway, reverse-proxy y board-db) y al terminar lee el access log de collaboration-lb (`up=`) para
contar qué réplica atendió cada petición.

Uso (desde la raíz del repo, con Docker; solo biblioteca estándar):
    python rendimiento/load-balancer/campana.py
    python rendimiento/load-balancer/campana.py --replicas 3 --vus 10,50 --duracion 20s

Resultados en rendimiento/load-balancer/resultados/:
    runs.jsonl           una línea JSON por corrida (lo que usa analizar.py)
    raw/*.json           resumen completo de k6 de cada corrida
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "resultados"
PROJECT = "p4lb"
SERVICE = "collaboration-api"
COMPOSE = [
    "docker",
    "compose",
    "-p",
    PROJECT,
    "--env-file",
    ".env.example",
    "-f",
    "docker-compose.yml",
    "-f",
    "notifications-module/compose.gateway.yml",
    "-f",
    "rendimiento/load-balancer/compose.override.yml",
]
UP_RE = re.compile(r'"GET (/boards\S*)" (\d{3}) .*?up=(\S+)')


def sh(args: list[str], *, check: bool = True, capture: bool = True) -> str:
    res = subprocess.run(
        args,
        cwd=ROOT,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"falló: {' '.join(args)}\n{res.stdout or ''}")
    return res.stdout or ""


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def scale(n: int) -> None:
    log(f"escalando {SERVICE} a {n} réplica(s)")
    sh([*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "600", "--scale", f"{SERVICE}={n}"])


def containers(service: str) -> list[str]:
    out = sh([*COMPOSE, "ps", service, "--format", "{{.Name}}"])
    return sorted(line.strip() for line in out.splitlines() if line.strip())


def replica_ips() -> dict[str, str]:
    """IP en la red `app` (la que ve collaboration-lb) -> nombre del contenedor."""
    mapping: dict[str, str] = {}
    for name in containers(SERVICE):
        fmt = "{{range $k, $v := .NetworkSettings.Networks}}{{$k}}={{$v.IPAddress}} {{end}}"
        for pair in sh(["docker", "inspect", "-f", fmt, name]).split():
            net, _, ip = pair.partition("=")
            if net.endswith("_app") and ip:
                mapping[ip] = name
    return mapping


class StatsSampler(threading.Thread):
    """Muestrea `docker stats` en bucle hasta que se le pide parar."""

    def __init__(self, names: list[str]) -> None:
        super().__init__(daemon=True)
        self.names = names
        self.samples: dict[str, list[float]] = {n: [] for n in names}
        self.mem: dict[str, list[float]] = {n: [] for n in names}
        self._halt = threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            out = sh(
                ["docker", "stats", "--no-stream", "--format", "{{json .}}", *self.names],
                check=False,
            )
            for line in out.splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                name = row.get("Name")
                if name in self.samples:
                    self.samples[name].append(float(row["CPUPerc"].rstrip("%") or 0))
                    self.mem[name].append(_mib(row.get("MemUsage", "0MiB").split("/")[0]))

    def stop(self) -> dict[str, dict[str, float]]:
        self._halt.set()
        self.join(timeout=30)
        result = {}
        for name, values in self.samples.items():
            # La primera muestra de cada contenedor mezcla el arranque de k6: se descarta.
            vals = values[1:] if len(values) > 2 else values
            result[name] = {
                "cpu_avg": round(statistics.fmean(vals), 1) if vals else 0.0,
                "cpu_max": round(max(vals), 1) if vals else 0.0,
                "mem_mib_max": round(max(self.mem[name]), 1) if self.mem[name] else 0.0,
                "muestras": len(values),
            }
        return result


def _mib(text: str) -> float:
    m = re.match(r"\s*([\d.]+)\s*([KMG]i?B|B)", text)
    if not m:
        return 0.0
    value, unit = float(m.group(1)), m.group(2)
    factor = {"B": 1 / 2**20, "KiB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024}
    return value * factor.get(unit, 1)


def distribution(since: str, until: str, ips: dict[str, str]) -> dict[str, object]:
    out = sh(
        [*COMPOSE, "logs", "collaboration-lb", "--no-log-prefix", "--since", since, "--until", until],
        check=False,
    )
    counts: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for line in out.splitlines():
        m = UP_RE.search(line)
        if not m:
            continue
        statuses[m.group(2)] += 1
        # Con reintento en otra réplica `up=` trae "a, b": cuenta la que respondió.
        addr = m.group(3).split(",")[-1].strip().rsplit(":", 1)[0]
        counts[ips.get(addr, addr)] += 1
    total = sum(counts.values())
    shares = {k: round(100 * v / total, 2) for k, v in sorted(counts.items())} if total else {}
    n = len(ips) or 1
    ideal = 100 / n
    max_dev = max((abs(s - ideal) / ideal * 100 for s in shares.values()), default=0.0)
    return {
        "peticiones_gateway": total,
        "por_replica": dict(sorted(counts.items())),
        "porcentaje": shares,
        "desviacion_max_pct": round(max_dev, 2),
        "status": dict(statuses),
    }


def run_k6(n: int, vus: int, duration: str, rep: int, *, record: bool) -> dict | None:
    tag = f"N{n}-vu{vus}-r{rep}"
    summary = f"/out/raw/{tag}.json" if record else "/out/raw/_calentamiento.json"
    watched = [*containers(SERVICE), *containers("collaboration-lb"), *containers("gateway"), *containers("reverse-proxy")]
    watched += containers("board-db")
    ips = replica_ips()
    sampler = StatsSampler(watched)
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    sampler.start()
    t0 = time.monotonic()
    sh(
        [
            *COMPOSE,
            "--profile",
            "bench",
            "run",
            "--rm",
            "-e",
            f"VUS={vus}",
            "-e",
            f"DURATION={duration}",
            "-e",
            f"SUMMARY={summary}",
            "k6",
            "run",
            "--quiet",
            "/scripts/lb_boards.js",
        ]
    )
    elapsed = time.monotonic() - t0
    stats = sampler.stop()
    time.sleep(1)
    until = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not record:
        return None

    data = json.loads((RESULTS / "raw" / f"{tag}.json").read_text(encoding="utf-8"))
    metrics = data["metrics"]
    dur = metrics["http_req_duration{fase:carga}"]["values"]
    reqs = metrics["http_reqs{fase:carga}"]["values"]["count"]
    failed = metrics["http_req_failed{fase:carga}"]["values"]["rate"]
    seconds = _seconds(duration)
    row = {
        "replicas": n,
        "vus": vus,
        "rep": rep,
        "duracion_s": seconds,
        "inicio": since,
        "peticiones": int(reqs),
        "throughput_rps": round(reqs / seconds, 2),
        "throughput_ok_rps": round(reqs * (1 - failed) / seconds, 2),
        "error_pct": round(100 * failed, 3),
        "lat_avg_ms": round(dur["avg"], 1),
        "lat_p50_ms": round(dur["med"], 1),
        "lat_p95_ms": round(dur["p(95)"], 1),
        "lat_p99_ms": round(dur["p(99)"], 1),
        "lat_max_ms": round(dur["max"], 1),
        "cpu": stats,
        "reparto": distribution(since, until, ips),
        "k6_s": round(elapsed, 1),
    }
    with (RESULTS / "runs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    rep_ = row["reparto"]
    log(
        f"{tag}: X={row['throughput_ok_rps']} req/s  p95={row['lat_p95_ms']} ms  "
        f"err={row['error_pct']}%  reparto={rep_['porcentaje']} (desv {rep_['desviacion_max_pct']}%)"
    )
    return row


def _seconds(text: str) -> float:
    m = re.fullmatch(r"(\d+)(s|m)", text)
    if not m:
        raise ValueError(f"duración no soportada: {text}")
    return float(m.group(1)) * (60 if m.group(2) == "m" else 1)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--replicas", default="1,2,3", help="valores de N (default 1,2,3)")
    ap.add_argument("--vus", default="10,50,100,200,400", help="niveles de VUs")
    ap.add_argument("--duracion", default="60s", help="duración de cada nivel (default 60s)")
    ap.add_argument("--nivel-clave", type=int, default=200, help="nivel con repeticiones")
    ap.add_argument("--reps", type=int, default=3, help="repeticiones en el nivel clave")
    ap.add_argument("--pausa", type=float, default=5.0, help="segundos entre corridas")
    args = ap.parse_args()

    (RESULTS / "raw").mkdir(parents=True, exist_ok=True)
    levels = [int(v) for v in args.vus.split(",")]
    for n in (int(x) for x in args.replicas.split(",")):
        scale(n)
        # El resolver de collaboration-lb renueva el DNS cada 10 s: espera a que vea todas las réplicas.
        time.sleep(12)
        log(f"N={n}: réplicas {sorted(replica_ips().values())}; calentamiento")
        run_k6(n, 20, "15s", 0, record=False)
        for vus in levels:
            reps = args.reps if vus == args.nivel_clave else 1
            for rep in range(1, reps + 1):
                time.sleep(args.pausa)
                run_k6(n, vus, args.duracion, rep, record=True)
    log("campaña terminada; siguiente paso: python rendimiento/load-balancer/analizar.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())

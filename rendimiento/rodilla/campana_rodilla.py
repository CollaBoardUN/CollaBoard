"""P4 · Curva de rodilla de GET /api/boards con collaboration-api x3 tras el gateway.

Carga cerrada (k6, pausa de 1 s) en niveles crecientes de VUs. Por cada nivel:
  rampa -> estabilización -> ventana medida (solo cuentan las respuestas que terminan
  dentro de la ventana; ver k6/rodilla_boards.js).
Mientras corre k6 se muestrean, con marca de tiempo, `docker stats` de TODOS los
contenedores (réplicas, gateway, reverse-proxy, board-db y el propio k6) y las
conexiones de board-db por estado (pg_stat_activity) cada segundo; las medias se
calculan solo dentro de la ventana. Al terminar se leen los logs del nivel: reparto por
réplica y códigos en el gateway, y errores conocidos (QueuePool, timeouts de upstream,
"no live upstreams", worker_connections...) en réplicas, gateway y reverse-proxy.

Uso (raíz del repo, solo biblioteca estándar):
    python rendimiento/rodilla/campana_rodilla.py --levantar --fase A --etiqueta A0-p4lb
    python rendimiento/rodilla/campana_rodilla.py --fase B --vus 3000,5000 --parar-si-error 1
    # Stack con R1 (proyecto p4r1*, lo exige el script de R1) y lecturas en el standby:
    python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --lecturas \
        --fase A --etiqueta A2-r1-con-lecturas

Resultados en rendimiento/rodilla/resultados/<etiqueta>/: runs.jsonl (una línea por nivel),
raw/<etiqueta>.json (resumen k6), series/<etiqueta>.json (muestras con tiempo),
logs/<etiqueta>.txt (salida de k6) y contexto.json (versión, datos de board-db).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "resultados"  # main() le añade la etiqueta de la campaña
PROJECT = "p4lb"
SERVICE = "collaboration-api"
REPLICAS = 3
K6_NAME = "rodilla-k6"
COMPOSE = [
    "docker", "compose", "-p", PROJECT, "--env-file", ".env.example",
    "-f", "docker-compose.yml",
    "-f", "notifications-module/compose.gateway.yml",
    "-f", "rendimiento/load-balancer/compose.override.yml",
    "-f", "rendimiento/rodilla/compose.rodilla.yml",
]
OVERLAY_R1 = ["-f", "r1/compose.replication.yml", "-f", "rendimiento/rodilla/compose.rodilla-r1.yml"]
OVERLAY_LECTURAS = ["-f", "docker-compose.read-replicas.yml"]
FASES = {
    # VUs, rampa, meseta (incluye la estabilización), estabilización: segundos.
    "A": {"vus": "1,50,100,200,300,400,500,600,800,1000,1500,2000", "ramp": 15, "hold": 75, "settle": 15},
    "B": {"vus": "3000,5000,8000,12000,16000,20000,25000,30000", "ramp": 60, "hold": 240, "settle": 60},
}
UP_RE = re.compile(r'"GET (/boards\S*)" (\d{3}) .*?up=(\S+)')
LOG_PATTERNS = {
    SERVICE: {
        "queuepool_timeout": re.compile(r"QueuePool limit"),
        "traceback": re.compile(r"Traceback"),
        "http_500": re.compile(r'" 500\b'),
        "operational_error": re.compile(r"OperationalError"),
    },
    "gateway": {
        "upstream_timed_out": re.compile(r"upstream timed out"),
        "no_live_upstreams": re.compile(r"no live upstreams"),
        "connect_failed": re.compile(r"connect\(\) failed"),
        "worker_connections": re.compile(r"worker_connections are not enough"),
        "limiting_conn_or_req": re.compile(r"limiting (connections|requests)"),
        "upstream_prematurely_closed": re.compile(r"upstream prematurely closed"),
    },
    "reverse-proxy": {
        "upstream_timed_out": re.compile(r"upstream timed out"),
        "connect_failed": re.compile(r"connect\(\) failed"),
        "worker_connections": re.compile(r"worker_connections are not enough"),
        "limiting_conn_or_req": re.compile(r"limiting (connections|requests)"),
        "too_many_open_files": re.compile(r"Too many open files"),
    },
}


def sh(args: list[str], *, check: bool = True, timeout: float | None = None) -> str:
    res = subprocess.run(
        args, cwd=ROOT, check=False, text=True, encoding="utf-8", errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"falló: {' '.join(args)}\n{res.stdout or ''}")
    return res.stdout or ""


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def keep_awake() -> None:
    """Evita la suspensión de Windows mientras dure este proceso (se revierte al salir)."""
    if sys.platform == "win32":
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)


def containers(service: str) -> list[str]:
    out = sh([*COMPOSE, "ps", service, "--format", "{{.Name}}"])
    return sorted(line.strip() for line in out.splitlines() if line.strip())


def replica_ips() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for name in containers(SERVICE):
        fmt = "{{range $k, $v := .NetworkSettings.Networks}}{{$k}}={{$v.IPAddress}} {{end}}"
        for pair in sh(["docker", "inspect", "-f", fmt, name]).split():
            net, _, ip = pair.partition("=")
            if net.endswith("_app") and ip:
                mapping[ip] = name
    return mapping


def _mib(text: str) -> float:
    m = re.match(r"\s*([\d.]+)\s*([KMG]i?B|B)", text)
    if not m:
        return 0.0
    factor = {"B": 1 / 2**20, "KiB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024, "GB": 1024}
    return float(m.group(1)) * factor.get(m.group(2), 1)


class Sampler(threading.Thread):
    """Ejecuta `fn` en bucle y guarda (tiempo del host, resultado)."""

    def __init__(self, fn, period: float) -> None:
        super().__init__(daemon=True)
        self.fn, self.period = fn, period
        self.samples: list[tuple[float, object]] = []
        self._halt = threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            start = time.time()
            try:
                value = self.fn()
            except Exception as exc:  # noqa: BLE001 - un fallo de muestreo no aborta el nivel
                value = {"error": str(exc)[:200]}
            self.samples.append(((start + time.time()) / 2, value))
            self._halt.wait(max(0.0, self.period - (time.time() - start)))

    def stop(self) -> list[tuple[float, object]]:
        self._halt.set()
        self.join(timeout=60)
        return self.samples


def docker_stats() -> dict[str, dict[str, float]]:
    out = sh(["docker", "stats", "--no-stream", "--format", "{{json .}}"], check=False, timeout=30)
    rows = {}
    for line in out.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        rows[row["Name"]] = {
            "cpu": float(row["CPUPerc"].rstrip("%") or 0),
            "mem": round(_mib(row.get("MemUsage", "0MiB").split("/")[0]), 1),
        }
    return rows


def pg_states(board_db: str):
    def fn() -> dict[str, int]:
        sql = (
            "select coalesce(state,'(sin estado)'), count(*) from pg_stat_activity "
            "where datname = current_database() group by 1"
        )
        out = sh(
            ["docker", "exec", board_db, "sh", "-c", f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "{sql}"'],
            check=False, timeout=10,
        )
        states = {}
        for line in out.splitlines():
            if "|" in line:
                k, _, v = line.rpartition("|")
                states[k] = int(v)
        return states
    return fn


def vm_clock_offset(container: str) -> float:
    """Diferencia (reloj de la VM de Docker - reloj de Windows) en segundos."""
    before = time.time()
    out = sh(["docker", "exec", container, "date", "+%s.%N"], timeout=10).strip()
    after = time.time()
    return float(out) - (before + after) / 2


def window_stats(samples, t_ini: float, t_fin: float) -> dict[str, dict[str, float]]:
    cpu: dict[str, list[float]] = defaultdict(list)
    mem: dict[str, list[float]] = defaultdict(list)
    for t, rows in samples:
        if t_ini <= t <= t_fin and isinstance(rows, dict) and "error" not in rows:
            for name, v in rows.items():
                cpu[name].append(v["cpu"])
                mem[name].append(v["mem"])
    return {
        n: {"cpu_avg": round(statistics.fmean(c), 1), "cpu_max": round(max(c), 1),
            "mem_mib_max": round(max(mem[n]), 1), "muestras": len(c)}
        for n, c in cpu.items()
    }


def pg_window(samples, t_ini: float, t_fin: float) -> dict[str, object]:
    maxima: Counter[str] = Counter()
    totals = []
    for t, states in samples:
        if t_ini <= t <= t_fin and isinstance(states, dict) and "error" not in states:
            for k, v in states.items():
                maxima[k] = max(maxima[k], v)
            totals.append(sum(states.values()))
    return {"max_por_estado": dict(maxima), "total_max": max(totals, default=0),
            "total_avg": round(statistics.fmean(totals), 1) if totals else 0, "muestras": len(totals)}


def read_logs(service: str, since: str, until: str) -> str:
    return sh([*COMPOSE, "logs", service, "--no-log-prefix", "--since", since, "--until", until],
              check=False, timeout=300)


def scan_logs(since: str, until: str, ips: dict[str, str]) -> dict[str, object]:
    result: dict[str, object] = {}
    for service, patterns in LOG_PATTERNS.items():
        text = read_logs(service, since, until)
        counts = {k: len(p.findall(text)) for k, p in patterns.items()}
        result[service] = {k: v for k, v in counts.items() if v}
        if service == "gateway":
            per_up: Counter[str] = Counter()
            statuses: Counter[str] = Counter()
            for line in text.splitlines():
                m = UP_RE.search(line)
                if not m:
                    continue
                statuses[m.group(2)] += 1
                addr = m.group(3).split(",")[-1].strip().rsplit(":", 1)[0]
                per_up[ips.get(addr, addr)] += 1
            total = sum(per_up.values())
            result["reparto"] = {
                "peticiones_gateway": total,
                "porcentaje": {k: round(100 * v / total, 2) for k, v in sorted(per_up.items())} if total else {},
                "status_gateway": dict(statuses),
            }
    return result


def sub(metrics: dict, name: str, field: str = "count", default=0):
    return metrics.get(name, {}).get("values", {}).get(field, default)


def run_level(fase: str, vus: int, cfg: dict, *, record: bool = True) -> dict | None:
    tag = f"{fase}-vu{vus}" if record else "calentamiento"
    ramp, hold, settle = cfg["ramp"], cfg["hold"], cfg["settle"]
    board_db = containers("board-db")[0]
    ips = replica_ips()
    sh(["docker", "rm", "-f", K6_NAME], check=False)
    offset = vm_clock_offset(board_db)
    stats = Sampler(docker_stats, 2.0)
    pg = Sampler(pg_states(board_db), 1.0)
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stats.start()
    pg.start()
    t_start = time.time()
    out = sh(
        [
            *COMPOSE, "--profile", "bench", "run", "--rm", "--no-deps", "--name", K6_NAME,
            "-e", f"VUS={vus}", "-e", f"RAMP={ramp}", "-e", f"HOLD={hold}", "-e", f"SETTLE={settle}",
            "-e", f"SUMMARY=/out/{RESULTS.name}/raw/{tag}.json",
            "k6", "run", "--quiet", "--no-color", "/scripts/rodilla_boards.js",
        ],
        check=False,
    )
    elapsed = time.time() - t_start
    stats_samples, pg_samples = stats.stop(), pg.stop()
    time.sleep(2)
    until = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    (RESULTS / "logs").mkdir(parents=True, exist_ok=True)
    (RESULTS / "logs" / f"{tag}.txt").write_text(out, encoding="utf-8")
    summary_path = RESULTS / "raw" / f"{tag}.json"
    if not summary_path.exists():
        raise RuntimeError(f"k6 no dejó resumen para {tag}:\n{out[-3000:]}")
    if not record:
        return None

    data = json.loads(summary_path.read_text(encoding="utf-8"))
    m = data["metrics"]
    t0_vm = data["setup_data"]["t0"] / 1000
    t_ini, t_fin = t0_vm + ramp + settle - offset, t0_vm + ramp + hold - offset
    window = hold - settle
    resp = sub(m, "resp_ventana")
    ok = sub(m, "ok_ventana")
    lat = m.get("lat_ventana", {}).get("values", {})
    codigos = {c: int(sub(m, f"codigo_ventana{{codigo:{c}}}")) for c in
               ["0", "200", "401", "429", "500", "502", "503", "504", "otro"]}
    codigos_total = {c: int(sub(m, f"codigo_total{{codigo:{c}}}")) for c in codigos}
    k6err = {k.split("ec:")[1].rstrip("}"): int(v["values"]["count"]) for k, v in m.items()
             if k.startswith("k6err_ventana{") and v["values"].get("count")}
    cpu = window_stats(stats_samples, t_ini, t_fin)
    reps = containers(SERVICE)
    rep_cpu = [cpu[r]["cpu_avg"] for r in reps if r in cpu]
    row = {
        "fase": fase, "vus": vus, "rampa_s": ramp, "meseta_s": hold, "estabilizacion_s": settle,
        "ventana_s": window, "inicio": since, "fin": until, "offset_reloj_vm_s": round(offset, 3),
        "respuestas": int(resp), "ok": int(ok),
        "throughput_rps": round(resp / window, 2), "throughput_ok_rps": round(ok / window, 2),
        "error_pct": round(100 * (resp - ok) / resp, 3) if resp else None,
        "lat_avg_ms": round(lat.get("avg", 0), 1), "lat_p50_ms": round(lat.get("med", 0), 1),
        "lat_p90_ms": round(lat.get("p(90)", 0), 1), "lat_p95_ms": round(lat.get("p(95)", 0), 1),
        "lat_p99_ms": round(lat.get("p(99)", 0), 1), "lat_max_ms": round(lat.get("max", 0), 1),
        "espera_avg_ms": round(sub(m, "espera_ventana", "avg"), 1),
        "conexion_avg_ms": round(sub(m, "conexion_ventana", "avg"), 2),
        "conexion_p95_ms": round(sub(m, "conexion_ventana", "p(95)"), 2),
        "codigos_ventana": {k: v for k, v in codigos.items() if v},
        "codigos_total": {k: v for k, v in codigos_total.items() if v},
        "errores_k6_ventana": k6err,
        "vus_max": int(sub(m, "vus_max", "max")),
        "cpu_replicas_avg": round(statistics.fmean(rep_cpu), 1) if rep_cpu else None,
        "cpu": cpu,
        "board_db_conexiones": pg_window(pg_samples, t_ini, t_fin),
        "logs": scan_logs(since, until, ips),
        "k6_s": round(elapsed, 1),
    }
    (RESULTS / "series").mkdir(parents=True, exist_ok=True)
    (RESULTS / "series" / f"{tag}.json").write_text(
        json.dumps({"t_ini": t_ini, "t_fin": t_fin, "stats": stats_samples, "pg": pg_samples}),
        encoding="utf-8",
    )
    with (RESULTS / "runs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    k6cpu = cpu.get(K6_NAME, {}).get("cpu_avg")
    log(
        f"{tag}: X={row['throughput_ok_rps']} req/s  avg={row['lat_avg_ms']} ms  p95={row['lat_p95_ms']} ms  "
        f"err={row['error_pct']}%  CPU réplicas={row['cpu_replicas_avg']}%  k6={k6cpu}%  "
        f"pg={row['board_db_conexiones']['total_max']}  códigos={row['codigos_ventana']}"
    )
    return row


def contexto() -> None:
    board_db = containers("board-db")[0]
    sql = "select (select count(*) from boards), (select count(*) from board_members)"
    counts = sh(["docker", "exec", board_db, "sh", "-c",
                 f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "{sql}"'], check=False).strip()
    ctx = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": sh(["git", "rev-parse", "--short", "HEAD"], check=False).strip(),
        "rama": sh(["git", "branch", "--show-current"], check=False).strip(),
        "replicas": containers(SERVICE),
        "proyecto": PROJECT,
        "compose": " ".join(COMPOSE),
        "lecturas_en_standby": sh(
            ["docker", "exec", containers(SERVICE)[0], "printenv", "BOARD_DB_READ_REPLICAS_ENABLED"],
            check=False,
        ).strip() or "false",
        "board_db_filas_boards_board_members": counts,
        "docker": sh(["docker", "info", "--format", "{{.NCPU}} CPUs, {{.MemTotal}} B"], check=False).strip(),
    }
    (RESULTS / "contexto.json").write_text(json.dumps(ctx, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"contexto: {ctx}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--fase", choices=sorted(FASES), required=True)
    ap.add_argument("--vus", help="niveles (por defecto los de la fase)")
    ap.add_argument("--rampa", type=int)
    ap.add_argument("--meseta", type=int)
    ap.add_argument("--estabilizacion", type=int)
    ap.add_argument("--pausa", type=float, default=20.0, help="segundos entre niveles")
    ap.add_argument("--levantar", action="store_true", help="levanta el stack con 3 réplicas")
    ap.add_argument("--parar-si-error", type=float, help="detener tras un nivel con error %% > este valor")
    ap.add_argument("--etiqueta", required=True, help="subcarpeta de resultados/ (p. ej. A0-p4lb)")
    ap.add_argument("--proyecto", default="p4lb", help="proyecto de Docker Compose (default p4lb)")
    ap.add_argument("--r1", action="store_true", help="añade el overlay de R1 (board-db-replica)")
    ap.add_argument("--lecturas", action="store_true", help="añade docker-compose.read-replicas.yml")
    ap.add_argument("--replicas", type=int, default=3, help="réplicas de collaboration-api (default 3)")
    args = ap.parse_args()

    global RESULTS, PROJECT, REPLICAS
    REPLICAS = args.replicas
    RESULTS = RESULTS / args.etiqueta
    PROJECT = args.proyecto
    COMPOSE[COMPOSE.index("-p") + 1] = PROJECT
    if args.r1:
        COMPOSE.extend(OVERLAY_R1)
    if args.lecturas:
        if not args.r1:
            raise SystemExit("--lecturas requiere --r1")
        COMPOSE.extend(OVERLAY_LECTURAS)

    keep_awake()
    (RESULTS / "raw").mkdir(parents=True, exist_ok=True)
    cfg = dict(FASES[args.fase])
    for key, val in (("ramp", args.rampa), ("hold", args.meseta), ("settle", args.estabilizacion)):
        if val is not None:
            cfg[key] = val
    if args.levantar:
        log(f"levantando el stack con {SERVICE}={REPLICAS}")
        sh([*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "600", "--scale", f"{SERVICE}={REPLICAS}"])
        time.sleep(12)  # el resolver del gateway renueva el DNS cada 5-10 s
    reps = containers(SERVICE)
    if len(reps) != REPLICAS:
        raise SystemExit(f"se esperaban {REPLICAS} réplicas y hay {len(reps)}: {reps}")
    contexto()
    log("calentamiento: 20 VUs")
    run_level(args.fase, 20, {"ramp": 5, "hold": 15, "settle": 5}, record=False)
    for vus in (int(v) for v in (args.vus or cfg["vus"]).split(",")):
        time.sleep(args.pausa)
        row = run_level(args.fase, vus, cfg)
        if args.parar_si_error is not None and row and (row["error_pct"] or 0) > args.parar_si_error:
            log(f"error {row['error_pct']} % > {args.parar_si_error} %: fin de la fase")
            break
    log("fase terminada; siguiente: python rendimiento/rodilla/analizar_rodilla.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())

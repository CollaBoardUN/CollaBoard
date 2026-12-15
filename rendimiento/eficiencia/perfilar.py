"""P4 · Increase efficiency of resource usage: perfil de CPU de collaboration-api.

Con UNA réplica de collaboration-api (el banco de P1, 1 CPU / 512 MiB) corre k6
(lb_boards.js: GET /api/boards y GET /api/boards/{id}) en un nivel que satura la
réplica y, mientras tanto, py-spy muestrea la pila de Python de la réplica.

py-spy corre en un contenedor aparte (imagen py-spy/Dockerfile) que comparte el
espacio de procesos de la réplica: la imagen de la API no se modifica. Se toman tres
perfiles a la vez, sin pausar el proceso (--nonblocking):
  - pilas-cpu.txt   (--gil): solo el hilo que tiene el GIL, es decir, el que ejecuta
                    Python. Es el costo de CPU de la réplica (la demanda D).
  - pilas-pared.txt (sin --gil): todos los hilos activos, incluidos los que esperan
                    la respuesta de board-db. Muestra dónde pasa el tiempo una petición.
  - flamegraph-cpu.svg: el perfil de CPU como gráfico de llamas (evidencia visual).

Uso (desde la raíz del repo, con el stack del banco de P1 levantado o no):
    python rendimiento/eficiencia/perfilar.py --etiqueta antes
    python rendimiento/eficiencia/perfilar.py --etiqueta despues --vus 50 --duracion 60s

Resultados en rendimiento/eficiencia/resultados/perfil/<etiqueta>/.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "load-balancer"))
import campana as lb  # noqa: E402  (mismo banco y utilidades que P1)

RESULTS = HERE / "resultados"
PYSPY_IMAGE = "collaboard-pyspy"


def build_pyspy() -> None:
    lb.sh(["docker", "build", "-q", "-t", PYSPY_IMAGE, str(HERE / "py-spy")])


def git_rev() -> str:
    rev = lb.sh(["git", "rev-parse", "--short", "HEAD"], check=False).strip()
    dirty = lb.sh(["git", "status", "--porcelain", "--", "colaboracion-module"], check=False)
    return rev + ("+cambios-sin-commit" if dirty.strip() else "")


def pyspy(
    replica: str, out_dir: Path, fmt: str, filename: str, seconds: int, rate: int, gil: bool
):
    """Lanza py-spy record contra la réplica; devuelve el Popen."""
    return subprocess.Popen(
        [
            "docker", "run", "--rm",
            f"--pid=container:{replica}",
            "--cap-add", "SYS_PTRACE",
            "-v", f"{out_dir}:/out",
            PYSPY_IMAGE,
            "record",
            "--pid", "1",
            "--subprocesses",   # PID 1 es `sh -c "alembic ... && uvicorn ..."`
            "--nonblocking",    # no pausa la réplica al muestrear
            "--rate", str(rate),
            "--duration", str(seconds),
            "--format", fmt,
            "--output", f"/out/{filename}",
            *(["--gil"] if gil else []),
        ],
        cwd=lb.ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def k6(vus: int, duration: str, summary_name: str) -> None:
    lb.sh(
        [
            *lb.COMPOSE, "--profile", "bench", "run", "--rm",
            "-v", f"{RESULTS}:/eff",
            "-e", f"VUS={vus}",
            "-e", f"DURATION={duration}",
            "-e", f"SUMMARY=/eff/{summary_name}",
            "k6", "run", "--quiet", "/scripts/lb_boards.js",
        ]
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--etiqueta", required=True, help="antes | despues | ...")
    ap.add_argument("--vus", type=int, default=50, help="VUs de k6 (default 50: satura N=1)")
    ap.add_argument("--duracion", default="60s", help="duración de k6 (default 60s)")
    ap.add_argument("--rate", type=int, default=200, help="muestras por segundo de py-spy")
    args = ap.parse_args()

    out_dir = RESULTS / "perfil" / args.etiqueta
    out_dir.mkdir(parents=True, exist_ok=True)
    build_pyspy()
    lb.scale(1)
    time.sleep(12)  # el resolver del gateway renueva el DNS cada pocos segundos
    replica = lb.containers(lb.SERVICE)[0]
    lb.log(f"réplica: {replica}; calentamiento")
    k6(20, "15s", f"perfil/{args.etiqueta}/_calentamiento.json")

    # py-spy empieza 5 s después que k6 y termina 5 s antes: solo régimen estable.
    seconds = lb._seconds(args.duracion)
    window = int(seconds) - 10
    sampler = lb.StatsSampler([replica, *lb.containers("board-db")])
    sampler.start()
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    procs = []

    def launch_profilers() -> None:
        time.sleep(5)
        procs.append(pyspy(replica, out_dir, "raw", "pilas-cpu.txt", window, args.rate, True))
        procs.append(pyspy(replica, out_dir, "raw", "pilas-pared.txt", window, args.rate, False))
        procs.append(
            pyspy(replica, out_dir, "flamegraph", "flamegraph-cpu.svg", window, args.rate, True)
        )

    import threading

    t = threading.Thread(target=launch_profilers, daemon=True)
    t.start()
    lb.log(f"k6 {args.vus} VUs durante {args.duracion}; py-spy {window} s a {args.rate} Hz")
    k6(args.vus, args.duracion, f"perfil/{args.etiqueta}/k6.json")
    t.join()
    for p in procs:
        out, _ = p.communicate(timeout=120)
        if p.returncode != 0:
            print(out, file=sys.stderr)
            raise SystemExit(f"py-spy falló (código {p.returncode})")
    stats = sampler.stop()

    data = json.loads((out_dir / "k6.json").read_text(encoding="utf-8"))
    m = data["metrics"]
    reqs = m["http_reqs{fase:carga}"]["values"]["count"]
    failed = m["http_req_failed{fase:carga}"]["values"]["rate"]
    dur = m["http_req_duration{fase:carga}"]["values"]
    x = reqs * (1 - failed) / seconds
    cpu = stats[replica]["cpu_avg"]
    meta = {
        "etiqueta": args.etiqueta,
        "inicio": started,
        "commit": git_rev(),
        "replica": replica,
        "vus": args.vus,
        "duracion_s": seconds,
        "pyspy": {"ventana_s": window, "rate_hz": args.rate, "nonblocking": True},
        "throughput_ok_rps": round(x, 2),
        "error_pct": round(100 * failed, 3),
        "lat_p50_ms": round(dur["med"], 1),
        "lat_p95_ms": round(dur["p(95)"], 1),
        "cpu": stats,
        # Ley de Utilización: D = U / X (U en fracción de 1 CPU).
        "demanda_cpu_ms": round(cpu / 100 / x * 1000, 2) if x else None,
    }
    (out_dir / "resumen.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    lb.log(
        f"X={meta['throughput_ok_rps']} req/s  p95={meta['lat_p95_ms']} ms  "
        f"CPU réplica={cpu}%  D={meta['demanda_cpu_ms']} ms  -> {out_dir}"
    )
    lb.log("siguiente: python rendimiento/eficiencia/analizar_perfil.py " + args.etiqueta)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Resume los perfiles de py-spy (pilas colapsadas) de collaboration-api.

Lee resultados/perfil/<etiqueta>/pilas-cpu.txt (--gil: CPU de Python) y
pilas-pared.txt (hilos activos: CPU + espera de board-db) y escribe junto a ellos:
    costos.md     tablas por perfil: % por capa (tiempo propio), % inclusivo de las
                  funciones de la app y top de funciones por tiempo propio.
    costos.json   lo mismo en JSON (lo usa comparar.py).

Uso:
    python rendimiento/eficiencia/analizar_perfil.py antes
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
FRAME_RE = re.compile(r"^(?P<func>.*?) \((?P<file>[^()]*?)(?::(?P<line>\d+))?\)$")

# Capa de un marco según la ruta de su archivo (gana la primera que coincide).
CAPAS = [
    ("App (colaboracion-module)", ("app/",)),
    ("SQLAlchemy (ORM / core)", ("sqlalchemy/",)),
    ("psycopg (driver PostgreSQL)", ("psycopg/", "psycopg_binary", "psycopg_pool")),
    ("Pydantic (validación / serialización)", ("pydantic/", "pydantic_core")),
    ("FastAPI (dependencias, rutas)", ("fastapi/",)),
    ("Starlette (middleware, routing)", ("starlette/",)),
    ("Uvicorn / servidor HTTP", ("uvicorn/", "httptools", "h11/")),
    ("anyio / threadpool", ("anyio/", "concurrent/futures", "threading.py", "queue.py")),
    ("asyncio (bucle de eventos)", ("asyncio/", "selectors.py", "uvloop")),
    ("logging", ("logging/",)),
    ("PyJWT (verificación del token)", ("jwt/",)),
    ("socket / DNS", ("socket.py", "ssl.py")),
    ("json", ("json/",)),
]

PERFILES = [
    ("cpu", "pilas-cpu.txt", "CPU de Python (py-spy --gil)"),
    ("pared", "pilas-pared.txt", "Tiempo de pared de los hilos activos (CPU + espera de board-db)"),
]


def is_app(file: str) -> bool:
    return file.startswith("app/") or "/app/app/" in file


def capa(file: str) -> str:
    if is_app(file):
        return CAPAS[0][0]
    for name, needles in CAPAS[1:]:
        if any(n in file for n in needles):
            return name
    return "Otros (stdlib, intérprete)"


def parse(path: Path):
    stacks: list[tuple[list[tuple[str, str]], int]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        body, _, count = raw.strip().rpartition(" ")
        try:
            n = int(count)
        except ValueError:
            continue
        frames = []
        for part in body.split(";"):
            m = FRAME_RE.match(part.strip())
            if m and m.group("file") and not part.startswith(("process ", "thread ")):
                frames.append((m.group("func"), m.group("file")))
        if frames:
            stacks.append((frames, n))
    return stacks


def resumir(path: Path) -> dict:
    stacks = parse(path)
    total = sum(n for _, n in stacks)
    if not total:
        raise SystemExit(f"perfil vacío: {path}")
    por_capa: Counter[str] = Counter()
    propio: Counter[str] = Counter()
    inclusivo: Counter[str] = Counter()
    for frames, n in stacks:
        func, file = frames[-1]
        por_capa[capa(file)] += n
        propio[f"{func} ({file.split('site-packages/')[-1]})"] += n
        for name in {f"{f} ({fl})" for f, fl in frames if is_app(fl)}:
            inclusivo[name] += n

    def pct(v: int) -> float:
        return round(100 * v / total, 1)

    return {
        "muestras": total,
        "por_capa_pct": {k: pct(v) for k, v in por_capa.most_common()},
        "app_inclusivo_pct": {k: pct(v) for k, v in inclusivo.most_common(20)},
        "top_propio_pct": {k: pct(v) for k, v in propio.most_common(20)},
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    etiqueta = sys.argv[1]
    out_dir = HERE / "resultados" / "perfil" / etiqueta
    meta_path = out_dir / "resumen.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    resultado = {}
    lines = [f"# Perfil de collaboration-api · {etiqueta}", ""]
    if meta:
        cpu = meta["cpu"][meta["replica"]]["cpu_avg"]
        lines += [
            f"- Commit: `{meta.get('commit')}` · k6 {meta.get('vus')} VUs durante "
            f"{meta.get('duracion_s'):.0f} s · py-spy {meta['pyspy']['ventana_s']} s a "
            f"{meta['pyspy']['rate_hz']} Hz",
            f"- X = **{meta.get('throughput_ok_rps')} req/s** · p95 = {meta.get('lat_p95_ms')} ms · "
            f"CPU réplica = {cpu} % · **D = U/X = {meta.get('demanda_cpu_ms')} ms** por petición",
        ]
    for key, fname, titulo in PERFILES:
        path = out_dir / fname
        if not path.exists():
            continue
        r = resumir(path)
        resultado[key] = r
        lines += ["", f"## {titulo}", "", f"Muestras: {r['muestras']}", ""]
        lines += ["### Por capa (tiempo propio)", "", "| Capa | % |", "|---|---:|"]
        lines += [f"| {k} | {v} |" for k, v in r["por_capa_pct"].items()]
        lines += ["", "### Funciones de la app (tiempo inclusivo)", "", "| Función | % |", "|---|---:|"]
        lines += [f"| `{k}` | {v} |" for k, v in r["app_inclusivo_pct"].items()]
        lines += ["", "### Top 20 por tiempo propio", "", "| Función (archivo) | % |", "|---|---:|"]
        lines += [f"| `{k}` | {v} |" for k, v in r["top_propio_pct"].items()]

    (out_dir / "costos.json").write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "costos.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())

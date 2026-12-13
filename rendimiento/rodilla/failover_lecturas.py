"""P4 · Failover de R1 con las lecturas repartidas entre primario y standby.

Comprueba que la táctica "lecturas en el standby" no rompe R1 (Cristian) y mide qué
ven los clientes cuando cae el primario:

  1. Carga continua por HTTPS (reverse-proxy :8443, CA de desarrollo verificada):
     N lectores con GET /api/boards y un escritor con POST /api/boards cada segundo.
  2. A los T_FALLO s se detiene board-db (docker stop) y se comprueba que no corre
     (fencing), igual que el experimento de R1.
  3. ESPERA_PROMOCION s después se promueve el standby con pg_promote().
  4. Se sigue midiendo hasta DURACION s.

Mide por segundo los códigos de lectura y escritura, y resume: lecturas fallidas y su
ventana, escrituras fallidas y RTO de escritura (desde el fallo hasta el primer POST 201
tras la promoción). Hipótesis: como el pool de lectura también conecta al standby, las
lecturas siguen respondiendo mientras el primario está caído (antes de promover); las
escrituras fallan hasta la promoción.

ES DESTRUCTIVO para el stack: deja board-db detenido y el standby promovido. Solo en el
laboratorio desechable p4r1rodilla (el nombre se comprueba).

Uso (raíz del repo): python rendimiento/rodilla/failover_lecturas.py --confirmo-laboratorio
Evidencia: rendimiento/rodilla/resultados/failover-lecturas/ (JSON + figura).
"""

from __future__ import annotations

import argparse
import json
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "resultados" / "failover-lecturas"
PROJECT = "p4r1rodilla"
PRIMARY, STANDBY = f"{PROJECT}-board-db-1", f"{PROJECT}-board-db-replica-1"
BASE = "https://localhost:8443"
PASSWORD = "Carga-P4-Rodilla-2026!"
CTX = ssl.create_default_context(cafile=str(ROOT / "gateway/certs/ca.crt"))


def sh(*args: str, check: bool = True) -> str:
    r = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {r.stdout}{r.stderr}")
    return r.stdout.strip()


def psql(container: str, sql: str) -> str:
    return sh("docker", "exec", container, "sh", "-c",
              f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "{sql}"', check=False)


def request(method: str, path: str, token: str | None = None, body: dict | None = None) -> tuple[int, float]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=15, context=CTX) as resp:
            resp.read()
            return resp.status, time.monotonic() - t0
    except urllib.error.HTTPError as exc:
        return exc.code, time.monotonic() - t0
    except Exception:  # noqa: BLE001 - timeout o conexión: se registra como 0
        return 0, time.monotonic() - t0


def login() -> str:
    body = json.dumps({"email": "rodilla-0@collaboard.test", "password": PASSWORD}).encode()
    req = urllib.request.Request(BASE + "/api/auth/login", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10, context=CTX) as resp:
        return json.loads(resp.read())["access_token"]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--confirmo-laboratorio", action="store_true")
    ap.add_argument("--solo-figura", metavar="JSON", help="regenera la figura de una corrida guardada")
    ap.add_argument("--lectores", type=int, default=10)
    ap.add_argument("--t-fallo", type=float, default=20)
    ap.add_argument("--espera-promocion", type=float, default=10)
    ap.add_argument("--duracion", type=float, default=70)
    args = ap.parse_args()
    if args.solo_figura:
        origen = Path(args.solo_figura)
        figura(json.loads(origen.read_text(encoding="utf-8")), origen.with_suffix(".png"))
        return 0
    if not args.confirmo_laboratorio:
        ap.error("es destructivo: pase --confirmo-laboratorio")

    if sh("docker", "inspect", "-f", "{{.State.Running}}", PRIMARY) != "true":
        raise SystemExit("board-db no está corriendo: el laboratorio ya se usó")
    lect = [sh("docker", "exec", c, "printenv", "BOARD_DB_READ_REPLICAS_ENABLED", check=False)
            for c in sh("docker", "ps", "--filter", f"name={PROJECT}-collaboration-api",
                        "--format", "{{.Names}}").split()]
    antes = {
        "replicas_api": len(lect),
        "lecturas_en_standby": lect,
        "replicacion": psql(PRIMARY, "SELECT application_name||'|'||state||'|'||sync_state FROM pg_stat_replication"),
        "synchronous_commit": psql(PRIMARY, "SHOW synchronous_commit"),
        "standby_en_recuperacion": psql(STANDBY, "SELECT pg_is_in_recovery()"),
    }
    print("antes:", antes)
    if not all(v == "true" for v in lect):
        raise SystemExit("las lecturas en el standby no están activas en todas las réplicas")

    token = login()
    eventos: list[tuple[float, str, int, float]] = []  # (t, tipo, código, latencia)
    lock = threading.Lock()
    alto = threading.Event()
    t0 = time.monotonic()

    def lector() -> None:
        while not alto.is_set():
            code, lat = request("GET", "/api/boards", token)
            with lock:
                eventos.append((time.monotonic() - t0, "GET", code, lat))
            time.sleep(0.1)

    def escritor() -> None:
        i = 0
        while not alto.is_set():
            code, lat = request("POST", "/api/boards", token, {"name": f"failover-{i}"})
            with lock:
                eventos.append((time.monotonic() - t0, "POST", code, lat))
            i += 1
            time.sleep(1.0)

    hilos = [threading.Thread(target=lector, daemon=True) for _ in range(args.lectores)]
    hilos.append(threading.Thread(target=escritor, daemon=True))
    for h in hilos:
        h.start()

    time.sleep(args.t_fallo)
    t_fallo = time.monotonic() - t0
    sh("docker", "stop", PRIMARY)
    corriendo = sh("docker", "inspect", "-f", "{{.State.Running}}", PRIMARY)
    print(f"[{t_fallo:.1f} s] board-db detenido (corriendo={corriendo})")
    time.sleep(args.espera_promocion)
    t_promo = time.monotonic() - t0
    promo = psql(STANDBY, "SELECT pg_promote()")
    print(f"[{t_promo:.1f} s] pg_promote() = {promo}")
    time.sleep(max(0.0, args.duracion - (time.monotonic() - t0)))
    alto.set()
    for h in hilos:
        h.join(timeout=20)

    despues = {"standby_en_recuperacion": psql(STANDBY, "SELECT pg_is_in_recovery()"),
               "primario_corriendo": corriendo}
    por_seg: dict[int, Counter] = defaultdict(Counter)
    for t, tipo, code, _ in eventos:
        por_seg[int(t)][f"{tipo} {code}"] += 1

    def resumen(tipo: str) -> dict:
        ev = [e for e in eventos if e[1] == tipo]
        malos = [e for e in ev if not (200 <= e[2] < 300)]
        return {
            "total": len(ev), "fallidas": len(malos),
            "codigos": dict(Counter(str(e[2]) for e in ev)),
            "primera_falla_s": round(min((e[0] for e in malos), default=0), 2) if malos else None,
            "ultima_falla_s": round(max((e[0] for e in malos), default=0), 2) if malos else None,
            "fallidas_antes_de_promover": sum(1 for e in malos if e[0] < t_promo),
            "ok_entre_fallo_y_promocion": sum(1 for e in ev if t_fallo <= e[0] < t_promo and 200 <= e[2] < 300),
        }

    post_ok = [e[0] for e in eventos if e[1] == "POST" and e[2] == 201 and e[0] > t_promo]
    resultado = {
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": sh("git", "rev-parse", "--short", "HEAD", check=False),
        "parametros": vars(args) | {"confirmo_laboratorio": True},
        "antes": antes, "despues": despues,
        "t_fallo_s": round(t_fallo, 2), "t_promocion_s": round(t_promo, 2),
        "lecturas": resumen("GET"), "escrituras": resumen("POST"),
        "rto_escritura_s": round(post_ok[0] - t_fallo, 2) if post_ok else None,
        "por_segundo": {str(k): dict(v) for k, v in sorted(por_seg.items())},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (OUT / f"failover-{stamp}.json").write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    figura(resultado, OUT / f"failover-{stamp}.png")
    print(json.dumps({k: v for k, v in resultado.items() if k != "por_segundo"}, indent=2, ensure_ascii=False))
    return 0


def figura(res: dict, destino: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import analizar_rodilla as ar

    # El último segundo queda incompleto al detener la carga: se omite.
    segs = [s for s in sorted(int(k) for k in res["por_segundo"])
            if s < int(res["parametros"]["duracion"])]

    def serie(pred):
        return [sum(v for k, v in res["por_segundo"][str(s)].items() if pred(k)) for s in segs]

    t_f, t_p = res["t_fallo_s"], res["t_promocion_s"]
    t_ok = t_f + res["rto_escritura_s"] if res.get("rto_escritura_s") else None
    fig, axes = plt.subplots(2, 1, figsize=(9, 6.4), sharex=True, gridspec_kw={"hspace": 0.45})
    for ax in axes:
        ax.axvspan(t_f, t_p, color="#eeeeee", zorder=0)
        for x in (t_f, t_p):
            ax.axvline(x, color=ar.TEXTO_2, linestyle=":", linewidth=1.2, zorder=1)

    a, b = axes
    a.plot(segs, serie(lambda k: k == "GET 200"), color=ar.AZUL, linewidth=2, label="GET 200 (correctas)")
    a.plot(segs, serie(lambda k: k.startswith("GET") and k != "GET 200"), color=ar.NARANJA,
           linewidth=2, label="GET con error")
    a.set_ylim(0, max(serie(lambda k: k.startswith("GET"))) * 1.35)
    lec = res["lecturas"]
    a.text((t_f + t_p) / 2, a.get_ylim()[1] * 0.4,
           f"primario caído\nsin promover:\n{lec['ok_entre_fallo_y_promocion']} GET 200",
           ha="center", va="center", fontsize=8, color=ar.TEXTO)

    ok = serie(lambda k: k == "POST 201")
    mal = serie(lambda k: k.startswith("POST") and k != "POST 201")
    b.bar(segs, ok, width=0.8, color=ar.AZUL, label="POST 201 (correctas)")
    b.bar(segs, mal, width=0.8, color=ar.NARANJA, label="POST con error (500)")
    b.set_ylim(0, 1.9)
    b.set_yticks([0, 1])
    esc = res["escrituras"]
    b.text((t_f + t_p) / 2, 1.4, f"{esc['fallidas']} POST\nfallidos\nen total", ha="center",
           va="center", fontsize=8, color=ar.TEXTO)
    if t_ok:
        b.annotate(f"RTO de escritura {res['rto_escritura_s']:.1f} s", xy=(t_ok, 1.0), xytext=(t_ok + 2, 1.45),
                   fontsize=8, color=ar.TEXTO, arrowprops=dict(arrowstyle="-", color=ar.TEXTO_2, lw=0.8))

    for ax in axes:
        ax.annotate("se detiene board-db", (t_f, 0.97), xycoords=("data", "axes fraction"),
                    xytext=(-4, 0), textcoords="offset points", ha="right", va="top",
                    fontsize=8, color=ar.TEXTO_2)
        ax.annotate("pg_promote() en el standby", (t_p, 0.97), xycoords=("data", "axes fraction"),
                    xytext=(4, 0), textcoords="offset points", ha="left", va="top",
                    fontsize=8, color=ar.TEXTO_2)
    ar.style(a, "a) Lecturas: GET /api/boards (pool repartido entre primario y standby)", "respuestas/s")
    ar.style(b, "b) Escrituras: POST /api/boards (siempre al primario)", "respuestas/s")
    a.legend(loc="center left", fontsize=8, frameon=False)
    b.legend(loc="upper right", fontsize=8, frameon=False)
    b.set_xlabel("segundos desde el inicio", color=ar.TEXTO_2, fontsize=9)
    fig.suptitle(f"Failover de R1 con lecturas en el standby: {lec['fallidas']} lecturas fallidas de {lec['total']}",
                 x=0.06, ha="left", fontsize=12, fontweight="bold", color=ar.TEXTO)
    fig.savefig(destino, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    sys.exit(main())

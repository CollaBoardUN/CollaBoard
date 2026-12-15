"""Demostración P1 · Load Balancer: la misma carga, sin y con el patrón.

  SIN el patrón: collaboration-api con 1 sola réplica (toda la carga cae en un proceso).
  CON el patrón: collaboration-lb (Nginx, least_conn) reparte entre 3 réplicas.

En ambas corridas k6 lanza la misma carga (por defecto 200 usuarios durante 30 s)
contra GET /api/boards y GET /api/boards/{id}, entrando por HTTPS como un navegador.
Al final muestra la tabla comparativa y cómo repartió el balanceador las peticiones.

Requisito: python demo-sustentacion/preparar.py
Uso:       python demo-sustentacion/p1_load_balancer.py [--vus 200] [--duracion 30s] [--sin-pausas]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

from comun import (COMPOSE, NEGRITA, RESULTADOS, ROOT, VERDE, FIN, compose, contenedores, escenario,
                   log, pausa, preparar_consola, sh, tabla, titulo)

UP_RE = re.compile(r"up=(\d+\.\d+\.\d+\.\d+):\d+")


def escalar(n: int) -> None:
    log(f"escalando collaboration-api a {n} réplica(s)")
    compose("up", "-d", "--wait", "--no-deps", "--scale", f"collaboration-api={n}", "collaboration-api")
    time.sleep(6)  # el balanceador vuelve a resolver el DNS cada 5 s (R2) y ve las réplicas nuevas
    log(f"réplicas activas: {', '.join(contenedores('collaboration-api'))}")


def ips_replicas() -> dict[str, str]:
    mapa = {}
    for c in contenedores("collaboration-api"):
        for ip in sh(["docker", "inspect", "-f",
                      "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", c]).split():
            mapa[ip] = c.rsplit("-", 1)[-1]
    return mapa


def k6(etiqueta: str, vus: int, duracion: str) -> dict:
    destino = RESULTADOS / f"p1-{etiqueta}.json"
    destino.unlink(missing_ok=True)
    RESULTADOS.mkdir(parents=True, exist_ok=True)
    desde = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cmd = [*COMPOSE, "--profile", "bench", "run", "--rm", "-e", f"VUS={vus}", "-e", f"DURATION={duracion}",
           "-e", f"SUMMARY=/demo/p1-{etiqueta}.json", "k6", "run", "--quiet", "/scripts/lb_boards.js"]
    log(f"k6: {vus} usuarios concurrentes durante {duracion} …")
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    t0 = time.monotonic()
    while proc.poll() is None:
        time.sleep(5)
        if proc.poll() is None:
            print(f"   … {time.monotonic() - t0:4.0f} s", flush=True)
    salida = proc.stdout.read() if proc.stdout else ""
    if proc.returncode != 0 or not destino.exists():
        raise SystemExit(f"k6 falló:\n{salida[-2000:]}")
    m = json.loads(destino.read_text(encoding="utf-8"))["metrics"]
    dur = m["http_req_duration{fase:carga}"]["values"]
    peticiones = m["http_reqs{fase:carga}"]["values"]["count"]
    fallidas = m["http_req_failed{fase:carga}"]["values"]["rate"]
    segundos = float(re.fullmatch(r"(\d+)s", duracion).group(1))

    lb = contenedores("collaboration-lb")[0]
    log_lb = sh(["docker", "logs", "--since", desde, lb], check=False)
    ips = ips_replicas()
    reparto = Counter(ips.get(ip, ip) for ip in UP_RE.findall(log_lb))
    total = sum(reparto.values()) or 1
    return {
        "rps": peticiones / segundos,
        "p95": dur["p(95)"], "avg": dur["avg"], "p50": dur["med"],
        "err": 100 * fallidas, "peticiones": int(peticiones),
        "reparto": {f"réplica {k}": f"{100 * v / total:.0f} %" for k, v in sorted(reparto.items())},
    }


def main() -> int:
    preparar_consola()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--vus", type=int, default=200)
    ap.add_argument("--duracion", default="30s", help="duración de cada corrida, en segundos (p. ej. 30s)")
    ap.add_argument("--sin-pausas", action="store_true", help="no espera Enter entre fases")
    args = ap.parse_args()
    pausas = not args.sin_pausas
    if not re.fullmatch(r"\d+s", args.duracion):
        ap.error("--duracion debe ser en segundos, p. ej. 30s")
    if not contenedores("collaboration-lb"):
        raise SystemExit("La pila de la demo no está corriendo: python demo-sustentacion/preparar.py")

    titulo("P1 · Rendimiento y escalabilidad · Load Balancer Pattern")
    escenario([
        ("Fuente", f"{args.vus} usuarios concurrentes (k6)"),
        ("Estímulo", f"consultan sus tableros sin pausa durante {args.duracion} (GET /api/boards y /{{id}})"),
        ("Artefacto", "collaboration-api detrás de collaboration-lb (Nginx, least_conn)"),
        ("Entorno", "operación normal, pila completa con TLS · cada réplica limitada a 1 CPU"),
        ("Respuesta", "el balanceador reparte las peticiones entre las réplicas sanas"),
        ("Medida", "throughput (req/s) y latencia p95, con 0 % de errores"),
    ])
    pausa(pausas, "Enter para correr SIN el patrón (1 réplica)")

    titulo("SIN el patrón · 1 réplica de collaboration-api")
    escalar(1)
    sin = k6("sin", args.vus, args.duracion)
    log(f"SIN: {sin['rps']:.0f} req/s · p95 {sin['p95']:.0f} ms · errores {sin['err']:.2f} %")
    pausa(pausas, "Enter para correr CON el patrón (3 réplicas tras collaboration-lb)")

    titulo("CON el patrón · collaboration-lb + 3 réplicas")
    escalar(3)
    con = k6("con", args.vus, args.duracion)
    log(f"CON: {con['rps']:.0f} req/s · p95 {con['p95']:.0f} ms · errores {con['err']:.2f} %")

    titulo("Resultado · misma carga, sin y con el patrón")
    def cambio(a: float, b: float) -> str:
        return f"{(b - a) / a * 100:+.0f} %" if a else "—"
    tabla(["Medida", "SIN (1 réplica)", "CON (LB + 3 réplicas)", "Cambio"], [
        ["Throughput", f"{sin['rps']:.0f} req/s", f"{con['rps']:.0f} req/s", f"×{con['rps'] / sin['rps']:.2f}"],
        ["Latencia p95", f"{sin['p95']:.0f} ms", f"{con['p95']:.0f} ms", cambio(sin['p95'], con['p95'])],
        ["Latencia promedio", f"{sin['avg']:.0f} ms", f"{con['avg']:.0f} ms", cambio(sin['avg'], con['avg'])],
        ["Errores", f"{sin['err']:.2f} %", f"{con['err']:.2f} %", ""],
        ["Peticiones atendidas", f"{sin['peticiones']}", f"{con['peticiones']}", ""],
    ])
    print(f"\n  {NEGRITA}Reparto del balanceador (CON):{FIN} " +
          " · ".join(f"{k}: {v}" for k, v in con["reparto"].items()))
    print(f"\n  {VERDE}Resúmenes de k6:{FIN} {RESULTADOS / 'p1-sin.json'} y {RESULTADOS / 'p1-con.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

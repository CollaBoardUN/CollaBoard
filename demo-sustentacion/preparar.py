"""Levanta la pila de la demostración (proyecto `p4r1demo`) y la deja lista para P1 y R1.

Qué deja corriendo:
  · Pila completa con TLS (reverse-proxy en https://localhost:8443).
  · collaboration-lb delante de 3 réplicas de collaboration-api (P1).
  · board-db con su hot standby board-db-replica, replicación síncrona
    (synchronous_commit = remote_apply) y lecturas repartidas en el standby (R1).

Es idempotente: si la pila ya está lista, solo lo comprueba.

Uso (desde la raíz del repositorio):
    python demo-sustentacion/preparar.py
    python demo-sustentacion/preparar.py --reiniciar      # borra la pila de la demo y la crea de cero
    python demo-sustentacion/preparar.py --parar-otros    # detiene otra pila que ocupe el puerto 8443
"""

from __future__ import annotations

import argparse
import sys
import time

from comun import (PRIMARIO, PROYECTO, STANDBY, VERDE, FIN, compose, contenedores,
                   corriendo, http, log, preparar_consola, psql, sh, usuario_demo)


def otros_en_8443() -> list[str]:
    salida = sh(["docker", "ps", "--filter", "publish=8443", "--format",
                 "{{.Names}}\t{{.Label \"com.docker.compose.project\"}}"], check=False)
    return [l.split("\t")[0] for l in salida.splitlines() if l and not l.endswith("\t" + PROYECTO)]


def esperar(cond, segundos: float, que: str) -> None:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        if cond():
            return
        time.sleep(2)
    raise SystemExit(f"Tiempo agotado esperando: {que}")


def replica_sincrona() -> bool:
    estado = psql(PRIMARIO, "SELECT state||'|'||sync_state FROM pg_stat_replication "
                            "WHERE application_name='board_standby'")
    return estado == "streaming|sync" and psql(PRIMARIO, "SHOW synchronous_commit") == "remote_apply"


def main() -> int:
    preparar_consola()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--reiniciar", action="store_true", help="borra la pila de la demo (y sus volúmenes) y la recrea")
    ap.add_argument("--parar-otros", action="store_true", help="detiene los contenedores de otra pila que usen el puerto 8443")
    args = ap.parse_args()

    otros = otros_en_8443()
    if otros:
        if not args.parar_otros:
            raise SystemExit(
                f"El puerto 8443 lo usa otra pila ({', '.join(otros)}).\n"
                "Deténgala (por ejemplo: docker compose down) o vuelva a correr con --parar-otros.")
        log(f"deteniendo {', '.join(otros)} (libera el puerto 8443; no borra datos)")
        sh(["docker", "stop", *otros])

    if args.reiniciar:
        log(f"borrando la pila {PROYECTO} y sus volúmenes")
        compose("down", "-v", "--remove-orphans")

    if corriendo(PRIMARIO) and corriendo(STANDBY) and replica_sincrona():
        log("la pila ya estaba lista; solo se comprueba")
    else:
        if contenedores("board-db-replica") and psql(STANDBY, "SELECT pg_is_in_recovery()") == "f":
            raise SystemExit("El standby fue promovido en una corrida anterior: use --reiniciar.")
        log("levantando la pila (la primera vez compila las imágenes: puede tardar varios minutos)")
        compose("up", "-d", "--build", "--wait", "--wait-timeout", "900",
                "--scale", "collaboration-api=3", "--scale", "board-db-replica=0", timeout=3600)

        log("R1 · habilitando conexiones de replicación en el primario (solo su propia red)")
        linea = 'host replication $POSTGRES_USER samenet scram-sha-256'
        sh(["docker", "exec", "-u", "root", PRIMARIO, "sh", "-c",
            f'L="{linea}"; grep -Fqx "$L" "$PGDATA/pg_hba.conf" || echo "$L" >> "$PGDATA/pg_hba.conf"'])
        psql(PRIMARIO, "SELECT pg_reload_conf()", check=True)
        if psql(PRIMARIO, "SHOW wal_level") != "replica":
            raise SystemExit("wal_level no es replica: falta el overlay r1/compose.replication.yml")

        log("R1 · creando el hot standby (pg_basebackup + streaming)")
        compose("up", "-d", "--no-deps", "board-db-replica")
        esperar(lambda: psql(STANDBY, "SELECT pg_is_in_recovery()") == "t", 120, "standby en recuperación")
        esperar(lambda: psql(PRIMARIO, "SELECT state FROM pg_stat_replication "
                                       "WHERE application_name='board_standby'") == "streaming",
                60, "replicación en streaming")

        log("R1 · activando la replicación síncrona (RPO = 0)")
        psql(PRIMARIO, "ALTER SYSTEM SET synchronous_standby_names = 'FIRST 1 (board_standby)'", check=True)
        psql(PRIMARIO, "ALTER SYSTEM SET synchronous_commit = 'remote_apply'", check=True)
        psql(PRIMARIO, "SELECT pg_reload_conf()", check=True)
        esperar(replica_sincrona, 30, "sync_state = sync")

    api = contenedores("collaboration-api")
    lecturas = [sh(["docker", "exec", c, "printenv", "BOARD_DB_READ_REPLICAS_ENABLED"], check=False) for c in api]
    if len(api) != 3 or not all(v == "true" for v in lecturas):
        log("ajustando collaboration-api a 3 réplicas con lecturas en el standby")
        compose("up", "-d", "--wait", "--no-deps", "--scale", "collaboration-api=3", "collaboration-api")

    log("prueba de humo por HTTPS")
    token = usuario_demo()
    c1, _ = http("POST", "/api/boards", token, {"name": "tablero de la demo"})
    c2, _ = http("GET", "/api/boards", token)
    if (c1, c2) != (201, 200):
        raise SystemExit(f"la prueba de humo falló: POST {c1}, GET {c2}")
    sh(["docker", "image", "inspect", "grafana/k6:0.54.0"], check=False) or sh(["docker", "pull", "grafana/k6:0.54.0"])

    print(f"\n{VERDE}Listo.{FIN} Pila {PROYECTO}: 3 réplicas de collaboration-api, "
          "board-db + standby síncrono, lecturas en el standby.")
    print("Siguiente: python demo-sustentacion/p1_load_balancer.py  |  python demo-sustentacion/r1_replicacion.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())

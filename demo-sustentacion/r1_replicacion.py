"""Demostración R1 · Replication Pattern (hot standby): se cae el primario, sin y con el patrón.

  SIN el patrón: se apaga antes el standby (board-db-replica), así que board-db es la única copia.
  CON el patrón: el hot standby síncrono sigue vivo y atiende las lecturas.

En las dos fases hay lectores continuos (GET /api/boards por HTTPS). A los pocos segundos
se detiene board-db (docker stop) y se cuenta, segundo a segundo, cuántas lecturas
responden bien y cuántas fallan. Al terminar se vuelve a encender todo, así que la demo
se puede repetir. Con --promover, al final de la fase CON se promueve el standby y se
mide el RTO de escritura (eso sí deja la pila cambiada: luego hay que correr
preparar.py --reiniciar).

Requisito: python demo-sustentacion/preparar.py
Uso:       python demo-sustentacion/r1_replicacion.py [--sin-pausas] [--promover]
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from collections import defaultdict

from comun import (NEGRITA, PRIMARIO, ROJO, STANDBY, VERDE, FIN, GRIS, corriendo, escenario, http, log,
                   pausa, preparar_consola, psql, sh, tabla, titulo, usuario_demo)

LECTORES = 8
T_FALLO = 8      # segundo en que se detiene board-db
VENTANA = 12     # segundos que se observa con el primario caído


def replica_sincrona() -> bool:
    estado = psql(PRIMARIO, "SELECT state||'|'||sync_state FROM pg_stat_replication "
                            "WHERE application_name='board_standby'")
    return estado == "streaming|sync"


def esperar(cond, segundos: float, que: str) -> None:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        if cond():
            return
        time.sleep(1)
    raise SystemExit(f"Tiempo agotado esperando: {que}")


def primario_listo() -> bool:
    return psql(PRIMARIO, "SELECT 1") == "1"


def fase(token: str) -> dict:
    """Lectores continuos; a los T_FALLO s se detiene board-db y se observa VENTANA s."""
    por_seg: dict[int, list[int]] = defaultdict(lambda: [0, 0])  # [ok, fallidas]
    lock, alto = threading.Lock(), threading.Event()
    t0 = time.monotonic()

    def lector() -> None:
        while not alto.is_set():
            codigo, _ = http("GET", "/api/boards", token, timeout=3)
            with lock:
                por_seg[int(time.monotonic() - t0)][0 if codigo == 200 else 1] += 1
            time.sleep(0.1)

    hilos = [threading.Thread(target=lector, daemon=True) for _ in range(LECTORES)]
    for h in hilos:
        h.start()
    caido = False
    for s in range(T_FALLO + VENTANA):
        if s == T_FALLO:
            t_caida = time.monotonic()
            sh(["docker", "stop", "-t", "2", PRIMARIO])
            caido = True
            print(f"   {ROJO}{NEGRITA}✖ board-db (primario) DETENIDO{FIN}")
        time.sleep(max(0.0, (s + 1) - (time.monotonic() - t0)))
        with lock:
            ok, mal = por_seg[s]
        estado = f"{ROJO}primario caído{FIN}" if caido else f"{GRIS}primario arriba{FIN}"
        color = ROJO if mal else VERDE
        print(f"   t={s:2d} s │ lecturas OK {ok:4d} │ {color}fallidas {mal:4d}{FIN} │ {estado}", flush=True)
    alto.set()
    for h in hilos:
        h.join(timeout=5)
    antes = [por_seg[s] for s in range(T_FALLO)]
    durante = [por_seg[s] for s in range(T_FALLO, T_FALLO + VENTANA)]
    ok_d, mal_d = sum(x[0] for x in durante), sum(x[1] for x in durante)
    return {"t_caida": t_caida, "ok_antes": sum(x[0] for x in antes), "mal_antes": sum(x[1] for x in antes),
            "ok_durante": ok_d, "mal_durante": mal_d,
            "disp_durante": 100 * ok_d / (ok_d + mal_d) if ok_d + mal_d else 0.0}


def restaurar(encender_standby: bool) -> None:
    log("restaurando: se vuelve a encender board-db" + (" y el standby" if encender_standby else ""))
    sh(["docker", "start", PRIMARIO])
    esperar(primario_listo, 90, "board-db listo")
    if encender_standby:
        sh(["docker", "start", STANDBY])
    esperar(replica_sincrona, 90, "standby de nuevo en streaming síncrono")
    time.sleep(3)
    log("restaurado: primario arriba y standby síncrono")


def calentar(token: str) -> None:
    """Tras restaurar, renueva las conexiones viejas de los pools antes de medir."""
    limite, seguidas = time.monotonic() + 30, 0
    while time.monotonic() < limite and seguidas < 40:
        codigo, _ = http("GET", "/api/boards", token, timeout=3)
        seguidas = seguidas + 1 if codigo == 200 else 0


def main() -> int:
    preparar_consola()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--sin-pausas", action="store_true", help="no espera Enter entre fases")
    ap.add_argument("--promover", action="store_true",
                    help="al final promueve el standby y mide el RTO de escritura (requiere --reiniciar después)")
    args = ap.parse_args()
    pausas = not args.sin_pausas

    if not (corriendo(PRIMARIO) and corriendo(STANDBY)) or psql(STANDBY, "SELECT pg_is_in_recovery()") != "t" \
            or not replica_sincrona():
        raise SystemExit("La pila de la demo no está lista: python demo-sustentacion/preparar.py "
                         "(o --reiniciar si se promovió el standby)")

    titulo("R1 · Confiabilidad · Replication Pattern (hot standby síncrono)")
    escenario([
        ("Fuente", "falla de infraestructura (se simula con docker stop)"),
        ("Estímulo", "se cae board-db, el primario de los tableros, con usuarios leyendo"),
        ("Artefacto", "board-db y su hot standby board-db-replica (replicación síncrona, remote_apply)"),
        ("Entorno", f"operación normal con {LECTORES} lectores continuos por HTTPS"),
        ("Respuesta", "las lecturas siguen atendiéndose desde el standby"),
        ("Medida", "% de lecturas exitosas mientras el primario está caído (objetivo: 100 %)"),
    ])
    token = usuario_demo()
    http("POST", "/api/boards", token, {"name": "tablero R1"})
    pausa(pausas, "Enter para la fase SIN el patrón (sin réplica)")

    titulo("SIN el patrón · board-db es la única copia")
    log("se apaga board-db-replica: el sistema queda como antes de R1")
    sh(["docker", "stop", "-t", "2", STANDBY])
    sin = fase(token)
    restaurar(encender_standby=True)
    calentar(token)
    pausa(pausas, "Enter para la fase CON el patrón (hot standby activo)")

    titulo("CON el patrón · hot standby board-db-replica activo")
    con = fase(token)
    rto = None
    if args.promover:
        log("promoviendo el standby (pg_promote) para recuperar las escrituras")
        psql(STANDBY, "SELECT pg_promote()", check=True)
        t_fallo = con["t_caida"]
        while time.monotonic() - t_fallo < 60:
            codigo, _ = http("POST", "/api/boards", token, {"name": "escritura tras failover"}, timeout=3)
            if codigo == 201:
                rto = time.monotonic() - t_fallo
                break
            time.sleep(0.5)
        log(f"primera escritura (POST 201) tras la caída: {rto:.1f} s" if rto else "no hubo POST 201 en 60 s")
        print(f"   {GRIS}La pila quedó con el standby promovido: para repetir, "
              f"python demo-sustentacion/preparar.py --reiniciar{FIN}")
    else:
        restaurar(encender_standby=False)

    titulo("Resultado · se cae el primario, sin y con el patrón")
    tabla(["Medida (primario caído)", "SIN réplica", "CON hot standby"], [
        ["Lecturas OK", str(sin["ok_durante"]), str(con["ok_durante"])],
        ["Lecturas fallidas", str(sin["mal_durante"]), str(con["mal_durante"])],
        ["Disponibilidad de lectura", f"{sin['disp_durante']:.1f} %", f"{con['disp_durante']:.1f} %"],
        ["Lecturas OK antes de la caída", str(sin["ok_antes"]), str(con["ok_antes"])],
    ])
    if rto:
        print(f"\n  {NEGRITA}RTO de escritura (caída → primer POST 201):{FIN} {rto:.1f} s")
    print(f"\n  {GRIS}Las escrituras siempre van al primario: sin promover, fallan mientras está caído. "
          f"La réplica síncrona garantiza RPO = 0 (nada confirmado se pierde).{FIN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

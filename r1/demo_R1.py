#!/usr/bin/env python3
"""Demostracion P4 R1 basada SOLO en la evidencia experimental publicada.

No inicia ni detiene contenedores, no escribe en el repositorio y no promueve PostgreSQL.
Uso: python3 r1/demo_R1.py [--auto] [--evidence-dir RUTA]
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EVIDENCE = ROOT / "docs/p4/evidencia/R1"


def evidence(directory: Path, prefix: str) -> tuple[dict, Path]:
    matches = sorted(directory.glob(f"r1-{prefix}-*.json"))
    if not matches:
        raise ValueError(f"Falta evidencia real: r1-{prefix}-*.json")
    path = matches[-1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("action") != prefix:
        raise ValueError(f"Evidencia inconsistente: {path.name}")
    return data, path


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Falta medida numerica real para {name}")
    result = float(value)
    if not (0 <= result < 1_000_000):
        raise ValueError(f"Medida fuera de rango para {name}: {value}")
    return result


def section(title: str, interactive: bool) -> None:
    if interactive:
        try:
            answer = input("\n[Intro] Continuar | q + Intro salir: ").strip().lower()
        except EOFError:
            answer = ""
        if answer == "q":
            raise KeyboardInterrupt()
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def show(directory: Path, interactive: bool) -> None:
    names = ("baseline", "standby", "synchronous", "status", "s4-regression", "failover")
    docs: dict[str, dict] = {}
    paths: dict[str, Path] = {}
    for name in names:
        docs[name], paths[name] = evidence(directory, name)
        require(docs[name].get("result") == "OK", f"{name} no es OK")

    base = docs["baseline"]
    standby = docs["standby"]
    sync = docs["synchronous"]
    status = docs["status"]
    s4 = docs["s4-regression"]
    failover = docs["failover"]

    require(base.get("outage_observed") is True, "Baseline: no se observo la caida")
    require(base.get("manual_reactivation_required") is True, "Baseline: falta recuperacion manual")
    require(standby.get("in_recovery") is True, "Standby: modo recovery no demostrado")
    require(sync.get("sync_state") == "sync", "Standby: sincronizacion no demostrada")
    require(sync.get("commit") == "remote_apply", "Falta remote_apply")
    require(status.get("standby_state") == "streaming|sync", "No se demostro streaming|sync")
    require(status.get("synchronous_commit") == "remote_apply", "No coincide synchronous_commit")
    require(s4.get("passed") == 10 and s4.get("failed") == 0, "S4 no obtuvo 10/10")
    require(s4.get("exit_code") == 0, "S4 termino con error")

    for key in ("primary_stopped", "promoted", "record_preserved", "write_after_promotion",
                "api_measured", "api_pre_failover_board_preserved",
                "api_post_failover_board_created", "rto_api_goal_met"):
        require(failover.get(key) is True, f"Failover: no se acredito {key}")
    require(failover.get("rpo_confirmed_rows_lost") == 0,
            "RPO: no se acredito conservacion del registro de prueba")
    sql_seconds = number(failover.get("rto_sql_seconds"), "RTO SQL")
    api_seconds = number(failover.get("rto_api_seconds"), "RTO REST")
    require(api_seconds <= 15, "RTO API no cumple el umbral de 15 s")

    print("CollaBoard | Prototipo 4 | R1 Replication Pattern")
    print("Responsable: Cristian Camilo Garcia Palacios | Rama: P4-JDSSC")
    print("DEMO SEGURA: reproduccion de datos medidos, NO un nuevo experimento.")

    section("1/5 - Problema original (P3): punto unico de fallo", interactive)
    print("ANTES: solo existia board-db. Al detenerlo, la BD quedaba indisponible.")
    print("OK  Se observo la caida y fue necesario reiniciar manualmente.")
    print("    El tiempo del baseline NO es el RTO del failover R1.")
    print(f"    Evidencia: {paths['baseline'].relative_to(ROOT) if paths['baseline'].is_relative_to(ROOT) else paths['baseline']}")

    section("2/5 - Diseno R1: primario y hot/warm spare", interactive)
    print("  collaboration-api (hasta 3 replicas, P1)")
    print("          | SQLAlchemy + psycopg (read-write, pool_pre_ping)")
    print("          v")
    print("  board-db [PRIMARY]  -- WAL Streaming sincronico --> board-db-replica [STANDBY]")
    print("                misma red aislada net-board; sin puerto publico")
    print("  Ante caida comprobada: detener primario -> pg_promote() -> nuevo PRIMARY")
    print("  No es eleccion automatica; promocion SUPERVISADA con fencing.")

    section("3/5 - Antes de la caida: sincronizacion confirmada", interactive)
    print("OK  pg_is_in_recovery() en standby: true")
    print("OK  pg_stat_replication: streaming | sync")
    print("OK  synchronous_commit: remote_apply")
    lag = status.get("sample_replay_lag_ms", "n/a")
    print(f"    replay_lag mostrado: {lag} (n/a NO demuestra 0 ms ni <50 ms)")
    print(f"    Evidencia: {paths['status'].name} y {paths['synchronous'].name}")

    section("4/5 - Despues de la caida: datos y servicio recuperados", interactive)
    print("OK  El script detuvo el primario y comprobo que estaba apagado.")
    print("OK  Se promovio el standby (pg_promote).")
    print("OK  El registro de control y el tablero anterior sobrevivieron.")
    print("OK  GET /api/boards/{id} = 200, POST /api/boards = 201 despues.")
    print(f"OK  RPO observado: {failover['rpo_confirmed_rows_lost']} registros de prueba perdidos")
    print(f"OK  RTO SQL:  {sql_seconds:.3f} s")
    print(f"OK  RTO REST: {api_seconds:.3f} s (meta <= 15 s)")
    print(f"    Evidencia: {paths['failover'].name}")

    section("5/5 - Regresion de seguridad S4 y conclusiones", interactive)
    print(f"OK  JWT, refresh rotatorio y logout: {s4['passed']}/10 pruebas")
    print(f"    Evidencia: {paths['s4-regression'].name}")
    print("LIMITES: ensayo controlado en UN host; no soporta caida fisica del host;")
    print("no prueba split-brain durante particiones; no hay autopromocion desatendida.")
    print("NO reiniciar el primario viejo: requiere pg_rewind o reconstruir el standby.")
    print("\nRESULTADO: OK - demostracion respaldada por evidencias reales de P4 R1.")
    print("No se modificaron datos, contenedores ni ramas.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auto", action="store_true", help="Sin pausas; ideal para verificar")
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE,
                        help="Ruta a los JSON de evidencia (por defecto, docs/p4/evidencia/R1)")
    args = parser.parse_args()
    try:
        show(args.evidence_dir.resolve(), interactive=sys.stdin.isatty() and not args.auto)
    except KeyboardInterrupt:
        print("\nDemostracion cancelada sin realizar cambios.")
        return 130
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

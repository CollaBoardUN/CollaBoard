"""Análisis de la campaña P4 · P1 Load Balancer (lee resultados/runs.jsonl).

Genera en rendimiento/load-balancer/resultados/:
    resumen.csv / resumen.md     tabla por N y VUs (promedio de repeticiones)
    criterios.json               medidas del escenario P1 con OK / FAIL
    graficas/*.png               throughput, p95, CPU y reparto entre réplicas

Uso: python rendimiento/load-balancer/analizar.py   (necesita matplotlib)
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "resultados"
GRAPHS = RESULTS / "graficas"
COLORS = {1: "#6B7280", 2: "#15803D", 3: "#0F5132"}  # gris = línea base, verde = P1


def load() -> list[dict]:
    rows = []
    with (RESULTS / "runs.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    if not rows:
        raise SystemExit("runs.jsonl está vacío: corre primero campana.py")
    return rows


def cpu_of(row: dict, prefix: str) -> list[float]:
    return [v["cpu_avg"] for k, v in row["cpu"].items() if prefix in k]


def aggregate(rows: list[dict]) -> dict[tuple[int, int], dict]:
    groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["replicas"], r["vus"])].append(r)
    agg = {}
    for (n, vus), rs in sorted(groups.items()):
        x = [r["throughput_ok_rps"] for r in rs]
        replica_cpu = [statistics.fmean(cpu_of(r, "collaboration-api")) for r in rs]
        agg[(n, vus)] = {
            "replicas": n,
            "vus": vus,
            "reps": len(rs),
            "throughput_ok_rps": round(statistics.fmean(x), 1),
            "throughput_sd": round(statistics.stdev(x), 1) if len(x) > 1 else 0.0,
            "lat_avg_ms": round(statistics.fmean(r["lat_avg_ms"] for r in rs), 1),
            "lat_p95_ms": round(statistics.fmean(r["lat_p95_ms"] for r in rs), 1),
            "lat_p99_ms": round(statistics.fmean(r["lat_p99_ms"] for r in rs), 1),
            "error_pct": round(statistics.fmean(r["error_pct"] for r in rs), 3),
            "cpu_replica_avg": round(statistics.fmean(replica_cpu), 1),
            "cpu_gateway": round(statistics.fmean(cpu_of(r, "-gateway-")[0] for r in rs), 1),
            "cpu_reverse_proxy": round(
                statistics.fmean(cpu_of(r, "reverse-proxy")[0] for r in rs), 1
            ),
            "cpu_board_db": round(statistics.fmean(cpu_of(r, "board-db")[0] for r in rs), 1),
            "reparto_desv_max_pct": round(
                max(r["reparto"]["desviacion_max_pct"] for r in rs), 2
            ),
            "reparto_pct": rs[0]["reparto"]["porcentaje"],
        }
    return agg


def write_tables(agg: dict) -> None:
    fields = [
        "replicas",
        "vus",
        "reps",
        "throughput_ok_rps",
        "throughput_sd",
        "lat_avg_ms",
        "lat_p95_ms",
        "lat_p99_ms",
        "error_pct",
        "cpu_replica_avg",
        "cpu_gateway",
        "cpu_reverse_proxy",
        "cpu_board_db",
        "reparto_desv_max_pct",
    ]
    with (RESULTS / "resumen.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(agg.values())

    lines = [
        "| N | VUs | Rep. | X (req/s) | p95 (ms) | Prom. (ms) | Error % | CPU réplica | "
        "CPU gateway | CPU board-db | Desv. reparto |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in agg.values():
        sd = f" ± {a['throughput_sd']}" if a["reps"] > 1 else ""
        lines.append(
            f"| {a['replicas']} | {a['vus']} | {a['reps']} | {a['throughput_ok_rps']}{sd} | "
            f"{a['lat_p95_ms']} | {a['lat_avg_ms']} | {a['error_pct']} | "
            f"{a['cpu_replica_avg']} % | {a['cpu_gateway']} % | {a['cpu_board_db']} % | "
            f"{a['reparto_desv_max_pct']} % |"
        )
    (RESULTS / "resumen.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def criteria(agg: dict, rows: list[dict]) -> dict:
    ns = sorted({n for n, _ in agg})
    vus_levels = sorted({v for _, v in agg})
    xmax = {n: max(agg[(n, v)]["throughput_ok_rps"] for v in vus_levels if (n, v) in agg) for n in ns}

    # Demandas de servicio (Ley de Utilización, U = X·D) en el nivel de N=1 con mayor
    # throughput: ahí la réplica está saturada y U/X da la demanda por petición.
    top = max((v for v in vus_levels if (1, v) in agg), key=lambda v: agg[(1, v)]["throughput_ok_rps"])
    base = agg[(1, top)]
    d_collab_ms = base["cpu_replica_avg"] / 100 / base["throughput_ok_rps"] * 1000
    d_db_ms = base["cpu_board_db"] / 100 / base["throughput_ok_rps"] * 1000
    d_gw_ms = (base["cpu_gateway"] + base["cpu_reverse_proxy"]) / 100 / base["throughput_ok_rps"] * 1000
    predicted = {n: round(min(n / d_collab_ms, 1 / d_db_ms) * 1000, 1) for n in ns}

    # Ley de Little con tiempo de pensar 0: VUs ≈ X · R.
    little = []
    for a in agg.values():
        little.append(
            {
                "replicas": a["replicas"],
                "vus": a["vus"],
                "x_por_r": round(a["throughput_ok_rps"] * a["lat_avg_ms"] / 1000, 1),
            }
        )

    key = 200 if all((n, 200) in agg for n in ns) else vus_levels[-1]
    p95_drop = (
        (agg[(1, key)]["lat_p95_ms"] - agg[(max(ns), key)]["lat_p95_ms"])
        / agg[(1, key)]["lat_p95_ms"]
        * 100
    )
    dev_multi = max(
        (a["reparto_desv_max_pct"] for a in agg.values() if a["replicas"] > 1), default=0.0
    )
    max_err = max(a["error_pct"] for a in agg.values())
    checks = {
        "escalado_2_replicas": {
            "valor": round(xmax.get(2, 0) / xmax[1], 2) if 2 in xmax else None,
            "meta": ">= 1.8",
            "ok": 2 in xmax and xmax[2] / xmax[1] >= 1.8,
        },
        "escalado_3_replicas": {
            "valor": round(xmax.get(3, 0) / xmax[1], 2) if 3 in xmax else None,
            "meta": ">= 2.4",
            "ok": 3 in xmax and xmax[3] / xmax[1] >= 2.4,
        },
        "caida_p95_nivel_clave": {
            "valor": round(p95_drop, 1),
            "nivel_vus": key,
            "meta": ">= 45 %",
            "ok": p95_drop >= 45,
        },
        "desviacion_reparto": {"valor": dev_multi, "meta": "< 10 %", "ok": dev_multi < 10},
        "errores_max_pct": {"valor": max_err, "meta": "0 %", "ok": max_err == 0},
    }
    result = {
        "xmax_rps": xmax,
        "demanda_ms": {
            "collaboration_api": round(d_collab_ms, 2),
            "board_db": round(d_db_ms, 2),
            "gateway_y_reverse_proxy": round(d_gw_ms, 2),
            "nivel_de_medida": f"N=1, {top} VUs",
        },
        "xmax_predicho_rps": predicted,
        "little": little,
        "criterios": checks,
        "resultado": "OK" if all(c["ok"] for c in checks.values()) else "FAIL",
        "corridas": len(rows),
    }
    (RESULTS / "criterios.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result


def plots(agg: dict) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    GRAPHS.mkdir(parents=True, exist_ok=True)
    ns = sorted({n for n, _ in agg})

    def series(n: int, key: str):
        pts = sorted((v, a[key]) for (m, v), a in agg.items() if m == n)
        return [p[0] for p in pts], [p[1] for p in pts]

    for key, ylabel, name, title in (
        ("throughput_ok_rps", "Throughput exitoso (req/s)", "throughput-vs-vus.png",
         "Throughput vs. VUs con N réplicas de collaboration-api"),
        ("lat_p95_ms", "Latencia p95 (ms)", "p95-vs-vus.png", "Latencia p95 vs. VUs"),
    ):
        fig, ax = plt.subplots(figsize=(8, 4.5), dpi=150)
        for n in ns:
            x, y = series(n, key)
            ax.plot(x, y, marker="o", color=COLORS.get(n, None), label=f"N = {n}")
        ax.set_xlabel("Usuarios virtuales concurrentes (VUs)")
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(GRAPHS / name)
        plt.close(fig)

    fig, axes = plt.subplots(1, len(ns), figsize=(4 * len(ns), 4), dpi=150, sharey=True)
    for ax, n in zip(axes if len(ns) > 1 else [axes], ns):
        x, rep = series(n, "cpu_replica_avg")
        _, db = series(n, "cpu_board_db")
        _, gw = series(n, "cpu_gateway")
        ax.plot(x, rep, marker="o", color=COLORS.get(n), label="CPU por réplica")
        ax.plot(x, db, marker="s", color="#7C3AED", label="CPU board-db")
        ax.plot(x, gw, marker="^", color="#D97706", label="CPU gateway")
        ax.set_title(f"N = {n}")
        ax.set_xlabel("VUs")
        ax.grid(alpha=0.3)
    axes_list = axes if len(ns) > 1 else [axes]
    axes_list[0].set_ylabel("CPU (% de 1 núcleo)")
    axes_list[0].legend(fontsize=8)
    fig.suptitle("Uso de CPU: réplicas de collaboration-api frente a board-db y gateway")
    fig.tight_layout()
    fig.savefig(GRAPHS / "cpu-vs-vus.png")
    plt.close(fig)

    multi = [n for n in ns if n > 1]
    if multi:
        fig, axes = plt.subplots(1, len(multi), figsize=(4.5 * len(multi), 4), dpi=150)
        for ax, n in zip(axes if len(multi) > 1 else [axes], multi):
            levels = sorted(v for (m, v) in agg if m == n)
            replicas = sorted({r for v in levels for r in agg[(n, v)]["reparto_pct"]})
            width = 0.8 / max(len(replicas), 1)
            for i, rep in enumerate(replicas):
                vals = [agg[(n, v)]["reparto_pct"].get(rep, 0) for v in levels]
                ax.bar(
                    [j + i * width for j in range(len(levels))],
                    vals,
                    width,
                    label=rep.replace("p4lb-", ""),
                )
            ax.axhline(100 / n, color="black", linestyle="--", linewidth=1, label="ideal")
            ax.set_xticks([j + width * (len(replicas) - 1) / 2 for j in range(len(levels))])
            ax.set_xticklabels([str(v) for v in levels])
            ax.set_xlabel("VUs")
            ax.set_ylabel("% de peticiones")
            ax.set_title(f"Reparto entre réplicas (N = {n})")
            ax.legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(GRAPHS / "reparto-replicas.png")
        plt.close(fig)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rows = load()
    agg = aggregate(rows)
    write_tables(agg)
    result = criteria(agg, rows)
    plots(agg)
    print((RESULTS / "resumen.md").read_text(encoding="utf-8"))
    print("X máx. medido (req/s):", result["xmax_rps"])
    print("X máx. predicho min(N/D_collab, 1/D_db):", result["xmax_predicho_rps"])
    print("Demandas (ms):", result["demanda_ms"])
    for name, c in result["criterios"].items():
        print(f"  {'OK  ' if c['ok'] else 'FAIL'} {name}: {c['valor']} (meta {c['meta']})")
    print(f"Resultado P1: {result['resultado']}")
    return 0 if result["resultado"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())

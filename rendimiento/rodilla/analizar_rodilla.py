"""Análisis de la curva de rodilla (P4): tabla, rodilla, quiebre y gráficas.

Lee resultados/<etiqueta>/runs.jsonl (campana_rodilla.py) y escribe en esa carpeta:
    resumen.md / resumen.csv   tabla por nivel
    criterios.json             rodilla, quiebre, demanda de CPU y comprobaciones de Little
    graficas/curva-rodilla.png latencia, throughput, CPU y errores frente a los VUs
    graficas/saturacion.png    R medido frente a R = N/X - Z (solo con niveles saturados)

Criterios (mismos que el lab 6):
  - Rodilla: menor nivel cuyo throughput alcanza >= 95 % del máximo observado; se
    confirma con el salto de latencia y la CPU del cuello de botella (~100 %).
  - Quiebre: menor nivel con errores en la ventana medida (error % > 0).

Uso: python rendimiento/rodilla/analizar_rodilla.py A0-p4lb ["título de la figura"]
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "resultados"
GRAFICAS = RESULTS / "graficas"
Z_S = 1.0  # pausa de cada VU (sleep)
REPLICAS = 3
PRIMARIO, STANDBY = "-board-db-1", "-board-db-replica-1"  # nombres de contenedor (sufijos)
TITULO = "Curva de rendimiento de GET /api/boards · collaboration-api ×3 tras el gateway"

# Paleta categórica de referencia (orden fijo) y tintas de texto/rejilla.
AZUL, NARANJA, AQUA, AMARILLO = "#257de0", "#f47230", "#00b894", "#f2a600"
TEXTO, TEXTO_2, REJILLA, REF = "#191919", "#666666", "#e6e6e6", "#8a8a8a"


def load() -> list[dict]:
    rows: dict[int, dict] = {}
    for line in (RESULTS / "runs.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["vus"]] = r  # si un nivel se repitió, cuenta la última corrida
    return [rows[k] for k in sorted(rows)]


def cpu_of(r: dict, needle: str) -> float | None:
    vals = [v["cpu_avg"] for k, v in r["cpu"].items() if needle in k]
    return round(statistics.fmean(vals), 1) if vals else None


def fmt_int(x: float, _pos=None) -> str:
    return f"{x:,.0f}".replace(",", " ")


def saturados_sin_err(rows: list[dict], knee: dict) -> list[dict]:
    return [r for r in rows if r["vus"] > knee["vus"] and not (r["error_pct"] or 0)]


def cuello_observado(rows: list[dict], knee: dict, tiers: dict) -> dict | None:
    sat = saturados_sin_err(rows, knee)
    medias = {}
    for tier, (get, _copies) in tiers.items():
        vals = [get(r) for r in sat if get(r) is not None]
        if vals:
            medias[tier] = round(statistics.fmean(vals), 1)
    if not medias:
        return None
    tier = max(medias, key=medias.get)
    return {"nivel": tier, "cpu_media_pct": medias[tier], "cpu_media_por_nivel_pct": medias}


def analyse(rows: list[dict]) -> dict:
    xs = [r["throughput_ok_rps"] for r in rows]
    xmax = max(xs)
    knee = next(r for r in rows if r["throughput_ok_rps"] >= 0.95 * xmax)
    fails = [r for r in rows if (r["error_pct"] or 0) > 0]
    first_fail = fails[0] if fails else None
    # Ley de utilización: D = U / X, con U en fracción de 1 CPU. Para las réplicas, cada
    # una atiende X/3. Se usa la zona lineal (U entre 20 % y 90 %): fuera del ruido de
    # reposo y antes de que la contención de la saturación infle la medida.
    tiers = {
        "collaboration_api (por réplica)": (lambda r: r["cpu_replicas_avg"], REPLICAS),  # noqa: E501
        "board_db (primario)": (lambda r: cpu_of(r, PRIMARIO), 1),
        "board_db_replica (standby)": (lambda r: cpu_of(r, STANDBY), 1),
        "gateway": (lambda r: cpu_of(r, "gateway"), 1),
        "reverse_proxy": (lambda r: cpu_of(r, "reverse-proxy"), 1),
    }
    demandas: dict[str, dict] = {}
    for tier, (get, copies) in tiers.items():
        per_level = []
        for r in rows:
            u = (get(r) or 0) / 100
            x = r["throughput_ok_rps"] / copies
            if 0.2 <= u <= 0.9 and x > 0:
                per_level.append({"vus": r["vus"], "D_ms": round(1000 * u / x, 2)})
        if per_level:
            d = statistics.fmean(p["D_ms"] for p in per_level)
            demandas[tier] = {"D_ms": round(d, 2), "Xmax_teorico_rps": round(copies * 1000 / d, 1),
                              "niveles": per_level}
    # Techo que predice la zona lineal: el menor Xmax entre los niveles del sistema. Bajo
    # contención la demanda real crece, así que es una cota optimista.
    limite_lineal = min(demandas, key=lambda t: demandas[t]["Xmax_teorico_rps"]) if demandas else None
    little = [
        {
            "vus": r["vus"],
            "X_medido": r["throughput_ok_rps"],
            "X_predicho_N_sobre_R_mas_Z": round(r["vus"] / (r["lat_avg_ms"] / 1000 + Z_S), 1),
        }
        for r in rows
    ]
    saturados = [r for r in rows if r["vus"] > knee["vus"]]
    return {
        "xmax_rps": xmax,
        "umbral_95_rps": round(0.95 * xmax, 1),
        "rodilla_vus": knee["vus"],
        "rodilla_rps": knee["throughput_ok_rps"],
        "quiebre_vus": first_fail["vus"] if first_fail else None,
        "quiebre_error_pct": first_fail["error_pct"] if first_fail else None,
        "ultimo_sin_errores_vus": max((r["vus"] for r in rows if not (r["error_pct"] or 0)), default=None),
        # Cuello de botella observado: el contenedor con más CPU media en los niveles
        # saturados (sin errores), en % de su cuota de 1 CPU.
        "cuello_de_botella": cuello_observado(rows, knee, tiers),
        "limite_zona_lineal": limite_lineal,
        "xmax_zona_lineal_rps": demandas[limite_lineal]["Xmax_teorico_rps"] if limite_lineal else None,
        "demanda_cpu_por_peticion": demandas,
        "cpu_en_saturacion": {
            "board_db": [cpu_of(r, PRIMARIO) for r in saturados_sin_err(rows, knee)],
            "board_db_replica": [cpu_of(r, STANDBY) for r in saturados_sin_err(rows, knee)],
            "replicas": [r["cpu_replicas_avg"] for r in saturados_sin_err(rows, knee)],
        },
        "little": little,
        "saturacion_R_vs_N_sobre_X_menos_Z": [
            {"vus": r["vus"], "R_esperado_s": round(r["vus"] / r["throughput_ok_rps"] - Z_S, 2),
             "R_medido_s": round(r["lat_avg_ms"] / 1000, 2)}
            for r in saturados if r["throughput_ok_rps"]
        ],
    }


def write_tables(rows: list[dict]) -> None:
    head = ["VUs", "X (req/s)", "avg (ms)", "p95 (ms)", "p99 (ms)", "máx (ms)", "error %",
            "CPU réplicas", "CPU board-db", "CPU standby", "CPU gateway", "CPU rev-proxy", "CPU k6",
            "conex. board-db máx", "reparto (%)"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    csv_rows = []
    for r in rows:
        rep = r["logs"].get("reparto", {}).get("porcentaje", {})
        reparto = " / ".join(f"{v:.1f}" for _, v in sorted(rep.items()))
        vals = [
            r["vus"], r["throughput_ok_rps"], r["lat_avg_ms"], r["lat_p95_ms"], r["lat_p99_ms"],
            r["lat_max_ms"], r["error_pct"], r["cpu_replicas_avg"], cpu_of(r, PRIMARIO), cpu_of(r, STANDBY),
            cpu_of(r, "gateway"), cpu_of(r, "reverse-proxy"), cpu_of(r, "rodilla-k6"),
            r["board_db_conexiones"]["total_max"], reparto,
        ]
        csv_rows.append(vals)
        lines.append("| " + " | ".join("" if v is None else str(v) for v in vals) + " |")
    (RESULTS / "resumen.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (RESULTS / "resumen.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerows(csv_rows)


def style(ax, title: str, ylabel: str) -> None:
    ax.set_title(title, loc="left", fontsize=11, fontweight="bold", color=TEXTO)
    ax.set_ylabel(ylabel, color=TEXTO_2, fontsize=9)
    ax.grid(True, color=REJILLA, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#bdbdbd")
    ax.tick_params(colors=TEXTO_2, labelsize=8)


def end_label(ax, x, y, text, color=TEXTO, dy=0) -> None:
    ax.annotate(text, (x, y), xytext=(6, dy), textcoords="offset points", fontsize=8,
                color=color, va="center")


def plot_curve(rows: list[dict], crit: dict) -> None:
    n = [r["vus"] for r in rows]
    has_errors = crit["quiebre_vus"] is not None
    panels = 4 if has_errors else 3
    fig, axes = plt.subplots(panels, 1, figsize=(9, 2.9 * panels + 0.6), sharex=True,
                             gridspec_kw={"hspace": 0.38})
    knee, brk = crit["rodilla_vus"], crit["quiebre_vus"]

    def marks(ax, label_top: bool = False) -> None:
        ax.axvline(knee, color=TEXTO_2, linestyle=":", linewidth=1.4)
        if brk:
            ax.axvline(brk, color=TEXTO_2, linestyle="--", linewidth=1.2)
        if label_top:
            ymax = ax.get_ylim()[1]
            ax.annotate(f"rodilla: {fmt_int(knee)} VUs", (knee, ymax), xytext=(4, -10),
                        textcoords="offset points", fontsize=8, color=TEXTO)
            if brk:
                ax.annotate(f"quiebre: {fmt_int(brk)} VUs", (brk, ymax), xytext=(-4, -10),
                            textcoords="offset points", fontsize=8, color=TEXTO, ha="right")

    # a) Latencia
    ax = axes[0]
    avg = [r["lat_avg_ms"] for r in rows]
    p95 = [r["lat_p95_ms"] for r in rows]
    ax.plot(n, avg, color=AZUL, linewidth=2, marker="o", markersize=4, label="Promedio")
    ax.plot(n, p95, color=NARANJA, linewidth=2, marker="o", markersize=4, label="p95")
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(FuncFormatter(fmt_int))
    style(ax, "a) Tiempo de respuesta", "ms (escala log)")
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    end_label(ax, n[-1], p95[-1], fmt_int(p95[-1]), dy=7)
    end_label(ax, n[-1], avg[-1], fmt_int(avg[-1]), dy=-7)
    marks(ax, label_top=True)

    # b) Throughput
    ax = axes[1]
    x = [r["throughput_ok_rps"] for r in rows]
    # Little solo vale sin errores: los 502 rápidos bajan R y la predicción no aplica.
    pred = [p["X_predicho_N_sobre_R_mas_Z"] if not (r["error_pct"] or 0) else float("nan")
            for p, r in zip(crit["little"], rows)]
    ax.plot(n, pred, color=REF, linewidth=1.2, linestyle="--", label="Little: N / (R + 1 s) (coincide con lo medido)")
    ax.plot(n, x, color=AZUL, linewidth=2, marker="o", markersize=4, label="Medido (respuestas 200)")
    ax.axhline(crit["umbral_95_rps"], color=REF, linewidth=1, linestyle=(0, (4, 3)))
    ax.annotate(f"95 % del máximo ({crit['umbral_95_rps']:.0f} req/s)", (n[0], crit["umbral_95_rps"]),
                xytext=(0, 4), textcoords="offset points", fontsize=8, color=TEXTO_2)
    ax.set_ylim(0, max(max(x), max(v for v in pred if v == v)) * 1.18)
    style(ax, "b) Throughput", "req/s")
    ax.legend(loc="center left", fontsize=8, frameon=False)
    k = next(r for r in rows if r["vus"] == knee)
    imax = max(range(len(x)), key=x.__getitem__)
    if n[imax] == knee:
        end_label(ax, knee, k["throughput_ok_rps"], f"{k['throughput_ok_rps']:.0f} req/s (máximo)", dy=10)
    else:
        end_label(ax, knee, k["throughput_ok_rps"], f"{k['throughput_ok_rps']:.0f} req/s", dy=-10)
        end_label(ax, n[imax], x[imax], f"máx. {x[imax]:.0f}", dy=10)
    marks(ax)

    # c) CPU
    ax = axes[2]
    rep = [r["cpu_replicas_avg"] for r in rows]
    db = [cpu_of(r, PRIMARIO) for r in rows]
    gen = [cpu_of(r, "rodilla-k6") for r in rows]
    ax.axhline(100, color=REF, linewidth=1, linestyle=(0, (4, 3)))
    ax.annotate("1 CPU = 100 %", (n[0], 100), xytext=(0, 4), textcoords="offset points",
                fontsize=8, color=TEXTO_2)
    ax.plot(n, rep, color=AZUL, linewidth=2, marker="o", markersize=4,
            label="collaboration-api (media de las 3 réplicas)")
    ax.plot(n, db, color=NARANJA, linewidth=2, marker="o", markersize=4, label="board-db (primario)")
    sb = [cpu_of(r, STANDBY) for r in rows]
    if any(v is not None for v in sb):
        ax.plot(n, [v if v is not None else float("nan") for v in sb], color=AMARILLO, linewidth=2,
                marker="s", markersize=4, label="board-db-replica (standby de R1)")
    ax.plot(n, [g if g is not None else float("nan") for g in gen], color=AQUA, linewidth=2,
            marker="o", markersize=4, label="k6 (generador, cuota 4 CPU = 400 %)")
    top = max(v for v in rep + db + gen + sb if v is not None)
    ax.set_ylim(0, max(120, top * 1.12))
    style(ax, "c) CPU por contenedor (media en la ventana medida)", "% de 1 CPU")
    ax.legend(loc="upper left", fontsize=8, frameon=False, bbox_to_anchor=(0, 0.78))
    marks(ax)

    if has_errors:
        ax = axes[3]
        err = [r["error_pct"] or 0 for r in rows]
        ax.plot(n, err, color=AZUL, linewidth=2, marker="o", markersize=4)
        style(ax, "d) Peticiones con error (ventana medida)", "% de respuestas")
        ax.set_ylim(0, max(5, max(err) * 1.15))
        end_label(ax, n[-1], err[-1], f"{err[-1]:.1f} %")
        marks(ax)

    last = axes[-1]
    last.set_xscale("log")
    last.xaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
    last.xaxis.set_minor_formatter(NullFormatter())
    last.xaxis.set_major_formatter(FuncFormatter(fmt_int))
    last.set_xlabel("Usuarios concurrentes (VUs, escala log) · cada VU: GET /api/boards y pausa de 1 s",
                    color=TEXTO_2, fontsize=9)
    fig.suptitle(TITULO,
                 x=0.06, ha="left", fontsize=12, fontweight="bold", color=TEXTO)
    GRAFICAS.mkdir(parents=True, exist_ok=True)
    fig.savefig(GRAFICAS / "curva-rodilla.png", dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_saturation(rows: list[dict], crit: dict) -> None:
    sat = [r for r in rows if r["vus"] >= crit["rodilla_vus"] and not (r["error_pct"] or 0)]
    if len(sat) < 3:
        return
    n = [r["vus"] for r in sat]
    r_med = [r["lat_avg_ms"] / 1000 for r in sat]
    xbar = statistics.fmean(r["throughput_ok_rps"] for r in sat)
    r_esp = [v / xbar - Z_S for v in n]
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(n, r_esp, color=REF, linewidth=1.2, linestyle="--",
            label=f"R = N / X − Z  (X = {xbar:.0f} req/s, Z = 1 s)")
    ax.plot(n, r_med, color=AZUL, linewidth=2, marker="o", markersize=5, label="R medido (promedio)")
    style(ax, "Tramo saturado: la respuesta crece lineal con los usuarios", "segundos")
    ax.xaxis.set_major_formatter(FuncFormatter(fmt_int))
    ax.set_xlabel("Usuarios concurrentes (VUs) · solo niveles saturados y sin errores", color=TEXTO_2, fontsize=9)
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    GRAFICAS.mkdir(parents=True, exist_ok=True)
    fig.savefig(GRAFICAS / "saturacion.png", dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    global RESULTS, GRAFICAS, TITULO
    if len(sys.argv) < 2:
        raise SystemExit("uso: analizar_rodilla.py <etiqueta> [título]")
    RESULTS = RESULTS / sys.argv[1]
    GRAFICAS = RESULTS / "graficas"
    if len(sys.argv) > 2:
        TITULO = sys.argv[2]
    global REPLICAS
    ctx = RESULTS / "contexto.json"
    if ctx.exists():
        REPLICAS = len(json.loads(ctx.read_text(encoding="utf-8")).get("replicas", [])) or REPLICAS
    rows = load()
    crit = analyse(rows)
    write_tables(rows)
    (RESULTS / "criterios.json").write_text(json.dumps(crit, indent=2, ensure_ascii=False), encoding="utf-8")
    plot_curve(rows, crit)
    plot_saturation(rows, crit)
    print((RESULTS / "resumen.md").read_text(encoding="utf-8"))
    print(json.dumps({k: v for k, v in crit.items() if k not in ("little", "demanda_por_nivel")},
                     indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

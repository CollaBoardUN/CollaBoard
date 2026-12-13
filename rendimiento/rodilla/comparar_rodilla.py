"""Compara campañas de rodilla: antes y después de cada táctica (P4).

Uso (después de analizar_rodilla.py sobre cada etiqueta):
    python rendimiento/rodilla/comparar_rodilla.py <salida> "<título>" \
        "A1-r1-1-replica=1 réplica" "A1-r1-sin-lecturas=3 réplicas (P1)" ...

Escribe en resultados/: <salida>.md y graficas/<salida>.png. Los paneles muestran latencia
y throughput por escenario; la CPU y el cuello de botella de cada uno van en la tabla (y en
la figura individual de cada campaña).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402

import analizar_rodilla as ar  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "resultados"
COLORES = [ar.AZUL, ar.NARANJA, ar.AQUA]  # orden fijo de la paleta


def cargar(etiqueta: str) -> tuple[list[dict], dict]:
    ar.RESULTS = RESULTS / etiqueta
    rows = ar.load()
    crit = json.loads((RESULTS / etiqueta / "criterios.json").read_text(encoding="utf-8"))
    return rows, crit


def tabla(campanas: list[tuple[str, str, list[dict], dict]]) -> str:
    head = ["Escenario", "Rodilla (VUs)", "X en la rodilla (req/s)", "X máx. (req/s)",
            "R a 1 VU (ms)", "R a 2000 VUs (ms)", "Errores", "Cuello de botella",
            "CPU primario en saturación", "CPU standby en saturación", "CPU réplicas en saturación"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for etiqueta, nombre, rows, crit in campanas:
        sat = crit.get("cpu_en_saturacion", {})
        def media(v):  # noqa: E306
            v = [x for x in (v or []) if x is not None]
            return f"{sum(v) / len(v):.0f} %" if v else "—"
        por_vus = {r["vus"]: r for r in rows}
        err = sum(r["respuestas"] - r["ok"] for r in rows)
        out.append("| " + " | ".join(str(x) for x in [
            f"{nombre} (`{etiqueta}`)", crit["rodilla_vus"], crit["rodilla_rps"], crit["xmax_rps"],
            por_vus.get(1, {}).get("lat_avg_ms", "—"), por_vus.get(2000, {}).get("lat_avg_ms", "—"),
            err, (crit.get("cuello_de_botella") or {}).get("nivel", "—"), media(sat.get("board_db")),
            media(sat.get("board_db_replica")), media(sat.get("replicas")),
        ]) + " |")
    return "\n".join(out) + "\n"


def figura(campanas, destino: Path, titulo: str) -> None:
    fig, axes = plt.subplots(2, 1, figsize=(9, 7.6), sharex=True, gridspec_kw={"hspace": 0.32})
    for i, (_, nombre, rows, crit) in enumerate(campanas):
        c = COLORES[i]
        n = [r["vus"] for r in rows]
        axes[0].plot(n, [r["lat_avg_ms"] for r in rows], color=c, linewidth=2, marker="o",
                     markersize=4, label=nombre)
        axes[1].plot(n, [r["throughput_ok_rps"] for r in rows], color=c, linewidth=2, marker="o",
                     markersize=4, label=nombre)
        k = crit["rodilla_vus"]
        for ax in axes:
            ax.axvline(k, color=c, linestyle=":", linewidth=1.4)
        # Etiqueta arriba de la línea punteada, escalonada por campaña: no tapa las curvas.
        axes[1].annotate(f"rodilla {ar.fmt_int(k)} VUs · {crit['rodilla_rps']:.0f} req/s",
                         (k, 0.95 - 0.075 * i), xycoords=("data", "axes fraction"),
                         xytext=(-4, 0), textcoords="offset points", ha="right", va="center",
                         fontsize=8, color=ar.TEXTO, zorder=5,
                         bbox=dict(boxstyle="square,pad=0.15", fc="white", ec="none"))
        axes[1].plot([k], [0.95 - 0.075 * i], marker="o", markersize=4, color=c,
                     transform=axes[1].get_xaxis_transform(), clip_on=False)
    axes[0].set_yscale("log")
    axes[0].yaxis.set_major_formatter(FuncFormatter(ar.fmt_int))
    ar.style(axes[0], "a) Tiempo de respuesta promedio", "ms (escala log)")
    ar.style(axes[1], "b) Throughput (respuestas 200 por segundo)", "req/s")
    axes[1].set_ylim(0, max(r["throughput_ok_rps"] for _, _, rows, _ in campanas for r in rows) * 1.45)
    for ax in axes:
        ax.legend(loc="upper left", fontsize=8, frameon=False)
    last = axes[-1]
    last.set_xscale("log")
    last.xaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
    last.xaxis.set_minor_formatter(NullFormatter())
    last.xaxis.set_major_formatter(FuncFormatter(ar.fmt_int))
    last.set_xlabel("Usuarios concurrentes (VUs, escala log) · cada VU: GET /api/boards y pausa de 1 s",
                    color=ar.TEXTO_2, fontsize=9)
    fig.suptitle(titulo, x=0.06, ha="left", fontsize=12, fontweight="bold", color=ar.TEXTO)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destino, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 5:
        raise SystemExit(__doc__)
    salida, titulo, *pares = sys.argv[1:]
    campanas = []
    for par in pares:
        etiqueta, _, nombre = par.partition("=")
        campanas.append((etiqueta, nombre or etiqueta, *cargar(etiqueta)))
    md = tabla(campanas)
    (RESULTS / f"{salida}.md").write_text(md, encoding="utf-8")
    figura(campanas, RESULTS / "graficas" / f"{salida}.png", titulo)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())

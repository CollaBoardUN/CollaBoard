"""Genera la grafica de concurrencia WebSocket de pizarra-api (estilo Lab 6) y tablas Markdown/CSV."""

import csv
import json
from pathlib import Path
import statistics
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE = Path(__file__).resolve().parent
RES = BASE / "resultados"


def parse_stats(path: Path):
    by_svc = {"gateway": [], "pizarra-api": [], "collaboration-api": []}
    mem_piz = []
    if not path.exists():
        return {k: 0.0 for k in by_svc}, 0.0
    with path.open(encoding="utf-8", errors="ignore") as fh:
        for row in csv.DictReader(fh):
            name = row.get("name", "")
            cpu_s = (row.get("cpu_pct") or "0").replace("%", "").strip()
            try:
                cpu = float(cpu_s)
            except ValueError:
                continue
            for svc in by_svc:
                if f"-{svc}-" in name:
                    by_svc[svc].append(cpu)
            if "-pizarra-api-" in name:
                mus = (row.get("mem_usage") or "").split("/")[0].strip()
                try:
                    if mus.endswith("GiB"):
                        mem_piz.append(float(mus[:-3]) * 1024.0)
                    elif mus.endswith("MiB"):
                        mem_piz.append(float(mus[:-3]))
                except ValueError:
                    pass
    return {k: (statistics.mean(v) if v else 0.0) for k, v in by_svc.items()}, (max(mem_piz) if mem_piz else 0.0)


def load_rows():
    rows = []
    for jf in sorted(RES.glob("k6-ws-*.json"), key=lambda p: int(p.stem.split("-")[2])):
        vus = int(jf.stem.split("-")[2])
        m = json.loads(jf.read_text(encoding="utf-8"))["metrics"]
        rtt = m.get("ws_rtt_ms") or {}
        msgs = m.get("ws_messages_received") or {}
        sent = m.get("ws_cursor_sent") or {}
        err = m.get("ws_errors") or {}
        cpus, mem_max = parse_stats(RES / f"stats-{vus}.csv")
        rows.append({
            "vus": vus,
            "msgs_total": int(msgs.get("count", 0)),
            "msg_s": float(msgs.get("rate", 0.0)),
            "sent_total": int(sent.get("count", 0)),
            "rtt_avg_ms": float(rtt.get("avg", 0.0)),
            "rtt_p50_ms": float(rtt.get("med", 0.0)),
            "rtt_p95_ms": float(rtt.get("p(95)", 0.0)),
            "rtt_max_ms": float(rtt.get("max", 0.0)),
            "err_pct": float(err.get("value", 0.0)) * 100.0,
            "cpu_pizarra": cpus["pizarra-api"],
            "cpu_gateway": cpus["gateway"],
            "cpu_collab": cpus["collaboration-api"],
            "mem_pizarra_mib": mem_max,
        })
    return rows


def find_knee(rows):
    # Rodilla: primer nivel donde CPU pizarra >= 90 % o p95 >= 250 ms o msg/s >= 95% del max
    max_msg = max(r["msg_s"] for r in rows)
    thr = 0.95 * max_msg
    knee = next((r for r in rows if r["cpu_pizarra"] >= 90.0 or r["msg_s"] >= thr), rows[-1])
    return knee, max_msg, thr


def plot_ws(rows, knee, max_msg, thr):
    vus = [r["vus"] for r in rows]
    avg = [max(0.5, r["rtt_avg_ms"]) for r in rows]
    p95 = [max(0.5, r["rtt_p95_ms"]) for r in rows]
    msg_s = [r["msg_s"] for r in rows]
    cpu = [r["cpu_pizarra"] for r in rows]
    err = [r["err_pct"] for r in rows]
    fail_row = next((r for r in rows if r["err_pct"] >= 1.0), None)

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": "#CCCCCC", "axes.linewidth": 0.8})
    fig, (ax1, ax2, ax3, ax4) = plt.subplots(4, 1, figsize=(9.6, 12.2), sharex=True)
    fig.suptitle(
        "CollaBoard P3 — Análisis de concurrencia WebSocket de pizarra-api (/ws/boards/{id})",
        fontsize=12.5, fontweight="bold", y=0.988
    )

    ax1.plot(vus, avg, marker="o", linewidth=2, color="#1976D2", label="RTT Promedio (ping→pong)")
    ax1.plot(vus, p95, marker="o", linewidth=2, color="#E64A19", label="RTT p95")
    ax1.set_xscale("log")
    ax1.set_yscale("log")
    ax1.axvline(knee["vus"], linestyle=":", color="#555555", linewidth=1.3)
    ax1.text(knee["vus"] * 0.92, max(p95) * 0.72, f"rodilla: {knee['vus']} VUs", ha="right", va="top", fontsize=9.5, fontweight="bold", color="#333333")
    if fail_row:
        ax1.axvline(fail_row["vus"], linestyle="--", color="#C62828", linewidth=1.3)
    ax1.annotate(f"{p95[-1]:,.1f} ms", (vus[-1], p95[-1]), xytext=(6, 2), textcoords="offset points", fontsize=8.5, color="#E64A19")
    ax1.set_title("a) Latencia RTT WebSocket vs clientes concurrentes en la misma sala", loc="left", fontsize=10.5, fontweight="bold")
    ax1.set_ylabel("RTT (ms, log)")
    ax1.grid(True, which="both", linestyle="-", alpha=0.22)
    ax1.legend(loc="upper left", frameon=False)

    ax2.plot(vus, msg_s, marker="o", linewidth=2, color="#1976D2")
    ax2.axhline(thr, linestyle="--", color="#666666", linewidth=1.1)
    ax2.axvline(knee["vus"], linestyle=":", color="#555555", linewidth=1.3)
    if fail_row:
        ax2.axvline(fail_row["vus"], linestyle="--", color="#C62828", linewidth=1.3)
    ax2.text(vus[0] * 1.15, thr + max_msg * 0.03, f"95 % del máximo ({thr:,.0f} msg/s)", fontsize=8.5, color="#555555")
    ax2.set_title("b) Throughput de difusión fan-out O(N²) (mensajes recibidos/s)", loc="left", fontsize=10.5, fontweight="bold")
    ax2.set_ylabel("Mensajes / s")
    ax2.set_ylim(0, max(10.0, max_msg * 1.18))
    ax2.grid(True, linestyle="-", alpha=0.22)

    ax3.plot(vus, cpu, marker="o", linewidth=2, color="#1976D2")
    ax3.axhline(100.0, linestyle="--", color="#666666", linewidth=1.1)
    ax3.axvline(knee["vus"], linestyle=":", color="#555555", linewidth=1.3)
    if fail_row:
        ax3.axvline(fail_row["vus"], linestyle="--", color="#C62828", linewidth=1.3)
    ax3.text(vus[0] * 1.15, 103.0, "límite del contenedor (1 CPU = 100 %)", fontsize=8.5, color="#555555")
    ax3.set_title("c) CPU de pizarra-api (media por nivel)", loc="left", fontsize=10.5, fontweight="bold")
    ax3.set_ylabel("CPU (%)")
    ax3.set_ylim(0, 114)
    ax3.grid(True, linestyle="-", alpha=0.22)

    ax4.plot(vus, err, marker="o", linewidth=2, color="#C62828")
    ax4.fill_between(vus, err, color="#FFCDD2", alpha=0.45)
    ax4.axvline(knee["vus"], linestyle=":", color="#555555", linewidth=1.3)
    if fail_row:
        ax4.axvline(fail_row["vus"], linestyle="--", color="#C62828", linewidth=1.3)
        for r in rows:
            if r["err_pct"] > 0:
                ax4.annotate(f"{r['err_pct']:.1f} %", (r["vus"], r["err_pct"]), xytext=(0, 7), textcoords="offset points", ha="center", fontsize=8.5, fontweight="bold", color="#C62828")
    ax4.set_title("d) Tasa de error / desconexión WebSocket (%)", loc="left", fontsize=10.5, fontweight="bold")
    ax4.set_ylabel("Errores (%)")
    ax4.set_xlabel("Clientes WebSocket concurrentes en la sala (VUs, escala log)")
    ax4.set_ylim(-2, max(10.0, max(err) * 1.25))
    ax4.set_xticks(vus)
    ax4.set_xticklabels([str(v) for v in vus])
    ax4.grid(True, linestyle="-", alpha=0.22)

    plt.tight_layout(rect=[0, 0, 1, 0.97])
    out_png = RES / "grafica-rodilla-pizarra-ws.png"
    plt.savefig(out_png, dpi=200)
    plt.close(fig)
    print(f"OK: {out_png}")


def write_outputs(rows, knee, max_msg, thr):
    csv_path = RES / "resultados-pizarra-ws.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"OK: {csv_path}")

    lines = [
        "# Análisis de concurrencia WebSocket — `pizarra-api` (`wss://gateway/ws/boards/{id}`)",
        "",
        "Escenario: $N$ clientes conectados simultáneamente a **una misma sala de tablero** sobre TLS 1.3 (`gateway` → `pizarra-api`, 1 CPU cada uno). Cada cliente envía `cursor` + `ping` cada 1 s. El servidor difunde cada cursor a los otros $N - 1$ clientes (**complejidad fan-out $O(N^2)$** en un único event loop de Python/FastAPI) y revalida permisos contra el PEP con caché de 2 s.",
        "",
        "| VUs | Mensajes recibidos | msg/s (fan-out) | RTT avg (ms) | RTT p50 (ms) | RTT p95 (ms) | RTT máx (ms) | Error % | CPU `pizarra-api` | CPU `gateway` | RAM máx `pizarra` (MiB) |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        b = "**" if r["vus"] == knee["vus"] else ""
        lines.append(
            f"| {b}{r['vus']}{b} | {r['msgs_total']:,} | {b}{r['msg_s']:,.1f}{b} | {b}{r['rtt_avg_ms']:.1f}{b} | "
            f"{r['rtt_p50_ms']:.1f} | {b}{r['rtt_p95_ms']:.1f}{b} | {r['rtt_max_ms']:.1f} | {r['err_pct']:.2f} % | "
            f"{b}{r['cpu_pizarra']:.1f} %{b} | {r['cpu_gateway']:.1f} % | {r['mem_pizarra_mib']:.1f} |"
        )

    lines += [
        "",
        f"## Lectura de resultados (rodilla en **{knee['vus']} VUs**)",
        "",
        f"- **Máximo fan-out observado:** `{max_msg:,.1f} msg/s`.",
        f"- **Rodilla:** **`{knee['vus']} VUs`** (`{knee['msg_s']:,.1f} msg/s`, RTT `p95 = {knee['rtt_p95_ms']:.1f} ms`, CPU `pizarra-api = {knee['cpu_pizarra']:.1f} %`).",
        "- **Por qué ocurre:** al compartir una sola sala, el número de mensajes difundidos por segundo crece cuadráticamente como $N \\times (N - 1)$. Al saturarse el único event loop de Python (1 CPU), los frames WebSocket se encolan y el RTT `ping→pong` se dispara exponencialmente.",
    ]

    md_path = RES / "tablas-pizarra-ws.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"OK: {md_path}")


def main():
    rows = load_rows()
    if not rows:
        raise SystemExit("No hay archivos k6-ws-*.json en resultados/")
    knee, max_msg, thr = find_knee(rows)
    plot_ws(rows, knee, max_msg, thr)
    write_outputs(rows, knee, max_msg, thr)


if __name__ == "__main__":
    main()

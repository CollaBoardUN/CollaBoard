#!/usr/bin/env python3
"""Captura Azure Monitor y controla validez por créditos de un bloque R3."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import shutil
import subprocess


REMAINING = "CPU Credits Remaining"
CORE = (REMAINING, "CPU Credits Consumed", "Percentage CPU")
AVERAGE = (*CORE, "VM Uncached IOPS Consumed Percentage", "VM Uncached Bandwidth Consumed Percentage",
           "VM Cached IOPS Consumed Percentage", "VM Cached Bandwidth Consumed Percentage",
           "OS Disk IOPS Consumed Percentage", "OS Disk Bandwidth Consumed Percentage",
           "OS Disk Target IOPS", "OS Disk Target Bandwidth", "OS Disk Latency", "OS Disk Queue Depth",
           "OS Disk Used Burst IO Credits Percentage", "OS Disk Used Burst BPS Credits Percentage",
           "Disk Read Operations/Sec", "Disk Write Operations/Sec")
TOTAL = ("Disk Read Bytes", "Disk Write Bytes", "Network In Total", "Network Out Total")
RATE = 4 * .60  # consumo neto máximo B4as_v2 a 100 %, créditos/min
EARN = 4 * .40  # acumulación máxima en reposo, créditos/min
GRAIN = timedelta(minutes=1)
RESOURCE = re.compile(r"/subscriptions/[0-9a-f-]{36}/resourceGroups/[A-Za-z0-9_.()-]+"
                      r"/providers/Microsoft\.Compute/virtualMachines/collaboard-r3", re.I)
SLOT = re.compile(r"(A0|A|B|C|D)\.(pixels|chat)\.[1-9][0-9]*\.[123]")


def utc(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("se requieren timestamps UTC explícitos")
    return stamp


def stamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def floor(value):
    return value.replace(second=0, microsecond=0)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def collect(resource, start, end, quick):
    if not RESOURCE.fullmatch(resource) or not start < end:
        raise ValueError("usar el Resource ID de collaboard-r3 y un intervalo UTC válido")
    az = shutil.which("az")
    if not az:
        raise ValueError("Azure CLI ausente; usar un cliente autenticado para captura de solo lectura")
    metrics = {}
    unavailable = []
    names = CORE if quick else (*AVERAGE, *TOTAL)
    for name in names:
        agg = "Total" if name in TOTAL else "Average"
        result = subprocess.run([az, "monitor", "metrics", "list", "--resource", resource, "--metric", name,
                                 "--aggregation", agg, "--interval", "PT1M", "--start-time", stamp(start),
                                 "--end-time", stamp(end), "--only-show-errors", "-o", "json"],
                                capture_output=True, timeout=45, check=False)
        if result.returncode:
            if name in CORE:
                raise ValueError(f"Azure Monitor no devolvió {name}; comprobar sesión y permiso de lectura")
            unavailable.append(name)
        else:
            raw = json.loads(result.stdout)
            metrics[name] = raw
            if not any(series.get("data") for metric in raw.get("value", []) for series in metric.get("timeseries", [])):
                unavailable.append(name)
    return {"resource": resource, "grain": "PT1M", "requested_start": stamp(start), "requested_end": stamp(end),
            "collected_utc": stamp(datetime.now(timezone.utc)), "metrics": metrics, "unavailable": unavailable}


def series(capture, name):
    if capture.get("grain") != "PT1M" or not RESOURCE.fullmatch(capture.get("resource", "")):
        raise ValueError("captura sin identidad de VM o granularidad PT1M")
    envelope = capture.get("metrics", {}).get(name, {})
    if not envelope:
        return {}
    if envelope.get("interval") != "PT1M":
        raise ValueError(f"Azure ajustó el grano de {name}")
    source = [metric for metric in envelope.get("value", [])
              if metric.get("name", {}).get("value", "").casefold() == name.casefold()]
    if not source:
        return {}
    if len(source) != 1 or len(source[0].get("timeseries", [])) > 1:
        raise ValueError(f"serie agregada ambigua: {name}")
    if not source[0].get("id", "").casefold().startswith(
            capture["resource"].casefold() + "/providers/microsoft.insights/metrics/"):
        raise ValueError(f"la serie no pertenece al recurso: {name}")
    rows = {}
    for item in next(iter(source[0].get("timeseries", [])), {}).get("data", []):
        sample = utc(item["timeStamp"])
        value = item.get("average")
        if sample != floor(sample) or sample in rows:
            raise ValueError(f"timestamp de minuto duplicado o desalineado: {name}")
        if type(value) in {int, float} and math.isfinite(value) and value >= 0:
            rows[sample] = value
    return rows


def admit(capture, now, seconds, low, high, ttl=45):
    if not (180 <= seconds <= 900 and 0 <= low < high <= 2304):
        raise ValueError("presupuesto de bloque o banda inválidos")
    aligned = [series(capture, name) for name in CORE]
    available = set.intersection(*(set(data) for data in aligned))
    closed = [point for point in available if point + GRAIN <= now]
    if not closed:
        return {"status": "PENDING_DATA", "reason": "sin minutos cerrados comunes"}
    newest = max(closed)
    lag = (now - newest).total_seconds()
    if lag > 240 or any(newest - offset * GRAIN not in available for offset in range(3)):
        return {"status": "PENDING_DATA", "reason": "datos atrasados o huecos en los últimos tres minutos"}
    credit = aligned[0][newest]
    age = (lag + ttl) / 60
    lower = max(0, credit - RATE * age)
    upper = min(2304, credit + EARN * age)
    required = RATE * seconds / 60
    allowed = lower >= max(low, required + RATE) and upper <= high
    return {"status": "ADMIT" if allowed else "HOLD", "bucket_utc": stamp(newest),
            "remaining_average": credit, "conservative_lower": lower, "conservative_upper": upper,
            "block_budget_seconds": seconds, "block_credits_worst_case": required, "reserve_credits": RATE,
            "band": [low, high], "expires_utc": stamp(now + timedelta(seconds=ttl))}


def classify(capture, gate, block):
    if gate.get("status") != "ADMIT" or gate.get("resource") != capture.get("resource"):
        return {"status": "NOT_VERIFIED", "reason": "falta admisión para el mismo recurso"}
    start, end = utc(block["started_utc"]), utc(block["finished_utc"])
    if (not start < end or not utc(gate["admitted_utc"]) <= start <= utc(gate["expires_utc"])
            or (end - start).total_seconds() > gate["block_budget_seconds"]
            or (gate["slot"], gate["protocol"]) != (block["slot"], block["protocol"])):
        return {"status": "NOT_VERIFIED", "reason": "inicio, duración o identidad fuera de la admisión"}
    target = floor(start) - GRAIN
    last = floor(end) + GRAIN
    aligned = [series(capture, name) for name in CORE]
    history = []
    while target <= last:
        history.append(target)
        target += GRAIN
    for sample in history:
        value = aligned[0].get(sample)
        if value == 0 and sample < end and sample + GRAIN > start:
            return {"status": "EXCLUDED_CREDIT_EXHAUSTION", "bucket_utc": stamp(sample),
                    "reason": "saldo observado cero en bloque; posible throttling"}
    if any(sample not in channel for sample in history for channel in aligned):
        return {"status": "NOT_VERIFIED", "reason": "faltan minutos completos, incluido el margen a ambos lados"}
    smallest = min(aligned[0][sample] for sample in history)
    if smallest <= RATE:
        return {"status": "NOT_VERIFIED", "reason": "el promedio PT1M no descarta agotar el saldo dentro del minuto"}
    if not block.get("protocol_pass"):
        return {"status": "EXCLUDED_PROTOCOL", "reason": "k6/runner no validó el bloque"}
    return {"status": "VERIFIED", "remaining_lowest_average": smallest, "minute_guard_credits": RATE}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    tasks = parser.add_subparsers(dest="task", required=True)
    cap = tasks.add_parser("collect")
    cap.add_argument("--resource", required=True)
    cap.add_argument("--start", required=True, type=utc)
    cap.add_argument("--end", required=True, type=utc)
    cap.add_argument("--quick", action="store_true")
    before = tasks.add_parser("admit")
    before.add_argument("--capture", required=True, type=Path)
    before.add_argument("--slot", required=True)
    before.add_argument("--protocol", required=True)
    before.add_argument("--ledger", required=True, type=Path)
    before.add_argument("--seconds", type=int, default=300)
    before.add_argument("--low", type=float, required=True)
    before.add_argument("--high", type=float, required=True)
    after = tasks.add_parser("classify")
    for flag in ("capture", "gate", "block"):
        after.add_argument("--" + flag, required=True, type=Path)
    for task in (cap, before, after):
        task.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    try:
        if args.task == "collect":
            result = collect(args.resource, args.start, args.end, args.quick)
        elif args.task == "admit":
            if not SLOT.fullmatch(args.slot) or not re.fullmatch("[A-Za-z0-9._-]{1,80}", args.protocol):
                raise ValueError("slot: B.pixels.100.1; protocolo: identificador de protocolo congelado")
            capture = read(args.capture)
            verified = any(entry["status"] == "VERIFIED"
                           and (entry["slot"], entry["protocol"], entry["resource"]) ==
                           (args.slot, args.protocol, capture["resource"])
                           for entry in (read(path) for path in args.ledger.glob("classification-*.json")))
            result = ({"status": "ALREADY_VERIFIED"} if verified
                      else admit(capture, now, args.seconds, args.low, args.high))
            result.update(slot=args.slot, protocol=args.protocol, resource=capture["resource"], admitted_utc=stamp(now))
        else:
            gate = read(args.gate)
            result = classify(read(args.capture), gate, read(args.block))
            result.update(slot=gate["slot"], protocol=gate["protocol"], resource=gate["resource"])
        write(args.out, result)
        print(result.get("status", "CAPTURED"))
        if result.get("status") in {"HOLD", "PENDING_DATA", "ALREADY_VERIFIED", "NOT_VERIFIED",
                                    "EXCLUDED_CREDIT_EXHAUSTION", "EXCLUDED_PROTOCOL"}:
            raise SystemExit(2)
    except (ValueError, KeyError, OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()

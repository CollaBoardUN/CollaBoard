"""Cálculos del banco. Los tiempos del observador son nanosegundos."""
from collections import Counter
import statistics
import time


GOOD = {"pixels": {200}, "chat": {200, 201}}


def clock_anchor():
    begin = time.perf_counter_ns()
    utc = time.time_ns()
    end = time.perf_counter_ns()
    return {"mono": (begin + end) // 2, "utc": utc, "capture_ns": end - begin}


def epoch_to_mono(utc, anchor):
    return utc - anchor["utc"] + anchor["mono"]


def election(samples, failure_ns):
    first = next((item for item in samples if item["kind"] == "hello" and item.get("primary")
                  and item.get("set") == "rs0" and item["started"] >= failure_ns), None)
    if first is None:
        return None
    previous = [item["started"] for item in samples if item["kind"] == "hello"
                and item["host"] == first["host"] and not item["primary"] and item["started"] < first["started"]]
    # La muestra anterior negativa y la respuesta afirmativa acotan el cambio visto por el cliente.
    bound = first["mono"] - max([failure_ns, *previous]) if previous else None
    return {**first, "resolution_bound_ms": bound / 1e6 if bound is not None else None}


def latency(values):
    times = sorted(values)
    if not times:
        return {}
    result = {"avg": statistics.fmean(times)}
    for label, percentile in (("p50", .50), ("p95", .95), ("p99", .99)):
        index = (len(times) - 1) * percentile
        low = int(index)
        result[label] = times[low] + (times[min(low + 1, len(times) - 1)] - times[low]) * (index - low)
    return result


def operation_id(service, event):
    return (event["x"], event["y"], event["color"], event["user"]) if service == "pixels" else event["message"]


def stored_id(service, value):
    return tuple(value[:4]) if service == "pixels" else value[0]


def queue_state(before, after):
    if not before or not after:
        return {"available": False, "drained": False, "pending_total": None}
    counters = {name: after[name] - before[name]
                for name in ("accepted", "confirmed", "failed", "unknown", "retries")}
    return {"available": True, "pending_total": after["pending"], **counters,
            "balanced": counters["accepted"] == after["pending"] + sum(
                counters[name] for name in ("confirmed", "failed", "unknown")) and min(counters.values()) >= 0,
            "drained": after["pending"] == 0}


def summarize(service, events, stream, final, started, anchor, fault=None, elected=None, rejoined=None):
    limit = started + 60_000
    measured = [item for item in events if started <= item["sent"] < limit]
    codes = Counter(item["status"] for item in measured)
    report = {"attempted": len(measured), "statuses": dict(codes),
              "latency_ms": latency(item["latency_ms"] for item in measured)}
    if service == "gateway":
        ok = sum(item["status"] == item["expected"] for item in measured)
        return {**report, "expected_responses": ok, "expected_per_s": ok / 60}

    accepted = {operation_id(service, item): item for item in measured if item["status"] in GOOD[service]}
    final_by_id = {}
    duplicates = 0
    for value in final:
        ident = stored_id(service, value)
        if ident not in accepted:
            continue
        duplicates += ident in final_by_id
        final_by_id[ident] = value
    errors = [item for item in (stream or []) if item.get("service") == service and item["kind"] == "stream_error"]
    first = {}
    for item in stream or []:
        if item.get("service") == service and item["kind"] == "commit":
            ident = stored_id(service, item["value"])
            if ident in accepted:
                first.setdefault(ident, item)
    in_window = epoch_to_mono(limit * 1_000_000, anchor)
    first_ok = None
    pre_fault = {}
    pre_acked = set()
    if fault:
        t0 = fault["mono"]
        pre_fault = {key: item["value"] for key, item in first.items() if item["mono"] < t0}
        pre_acked = {key for key, item in accepted.items() if service == "chat" and item["status"] == 201
                     and epoch_to_mono(item["received"] * 1_000_000, anchor) < t0}
        eligible = [item for key, item in first.items() if
                    epoch_to_mono(accepted[key]["sent"] * 1_000_000, anchor) > t0
                    and (not rejoined or item["mono"] < rejoined["mono"])]
        if eligible:
            first_ok = min(eligible, key=lambda item: item["mono"])
    lost = {key for key, value in pre_fault.items() if final_by_id.get(key) != value}
    lost.update(pre_acked - final_by_id.keys())
    resolution_ok = (elected and elected["resolution_bound_ms"] is not None
                     and elected["resolution_bound_ms"] <= 100)
    ordered = first_ok and elected and fault["mono"] <= elected["mono"] <= first_ok["mono"]
    missing = accepted.keys() - final_by_id.keys()
    return {**report, "admitted": len(accepted), "admitted_per_s": len(accepted) / 60,
            "durable_in_window_per_s_lower_bound": (
                sum(item["mono"] <= in_window for item in first.values()) / 60 if stream is not None else None),
            "durable_final": len(final_by_id), "unconfirmed_sequences": sorted(accepted[key]["seq"] for key in missing),
            "duplicates": duplicates, "stream_errors": errors,
            "first_confirmation": first_ok,
            "rto_observed_ms": (first_ok["mono"] - fault["mono"]) / 1e6 if first_ok else None,
            "rto_valid": bool(ordered and resolution_ok and not errors),
            "rpo_prefault_count": len(pre_acked | pre_fault.keys()),
            "rpo_absent_or_changed_sequences": sorted(accepted[key]["seq"] for key in lost)}

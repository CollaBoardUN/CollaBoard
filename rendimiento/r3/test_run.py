import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as runner
from results import election, operation_id, queue_state, summarize
from isolate_control_volumes import isolated


def attempt(seq, sent, service="pixels", code=200):
    return {"service": service, "seq": seq, "x": seq, "y": 2, "color": "#EF4444",
            "user": f"fixture-vu-{seq}", "message": f"fixture-{seq}", "sent": sent,
            "received": sent+50, "status": code, "latency_ms": 20}


def commit(event, at, version=1):
    service = event["service"]
    value = [*operation_id(service, event), 1, version, "mongo"] if service == "pixels" \
        else [event["message"], "mongo"]
    return {"kind": "commit", "service": service, "mono": at * 1_000_000, "value": value}


class Benchmark(unittest.TestCase):
    def test_precise_election_and_post_fault_confirmation(self):
        t0 = {"mono": 3_000_000_000}
        samples = [
            {"kind": "hello", "host": "secondary", "primary": False, "set": "rs0",
             "started": 3_025_000_000, "mono": 3_030_000_000},
            {"kind": "hello", "host": "secondary", "primary": True, "set": "rs0",
             "started": 3_100_000_000, "mono": 3_105_000_000},
        ]
        picked = election(samples, t0["mono"])
        self.assertEqual(picked["resolution_bound_ms"], 80)
        one, two = attempt(1, 1100), attempt(2, 3200)
        pre, post = commit(one, 1500), commit(two, 3300)
        result = summarize("pixels", [one, two], [pre, post], [pre["value"], post["value"]],
                           1000, {"mono": 0, "utc": 0}, t0, picked, {"mono": 4_000_000_000})
        self.assertEqual(result["rto_observed_ms"], 300)
        self.assertTrue(result["rto_valid"])
        self.assertEqual(result["rpo_prefault_count"], 1)

    def test_late_t1_is_not_accepted_as_election(self):
        event = attempt(1, 3200, "chat", 201)
        item = commit(event, 3400)
        result = summarize("chat", [event], [item], [item["value"]], 1000, {"mono": 0, "utc": 0},
                           {"mono": 3_000_000_000}, {"mono": 3_800_000_000, "resolution_bound_ms": 80},
                           {"mono": 4_000_000_000})
        self.assertFalse(result["rto_valid"])
        self.assertEqual(result["rto_observed_ms"], 400)

    def test_waiting_work_not_counted_as_durable_and_unknown_accounted(self):
        before = {"accepted": 0, "confirmed": 0, "failed": 0, "unknown": 0, "retries": 0}
        pending = {"accepted": 2, "confirmed": 1, "failed": 0, "unknown": 0, "retries": 5, "pending": 1}
        terminal = dict(pending, pending=0, unknown=1)
        self.assertFalse(queue_state(before, pending)["drained"])
        self.assertTrue(queue_state(before, terminal)["balanced"])
        self.assertEqual(queue_state(before, terminal)["unknown"], 1)
        one, two = attempt(1, 1100), attempt(2, 1200)
        sample = commit(one, 65_000)
        result = summarize("pixels", [one, two], [sample], [sample["value"]], 1000, {"mono": 0, "utc": 0})
        self.assertEqual(result["durable_final"], 1)
        self.assertEqual(result["durable_in_window_per_s_lower_bound"], 0)
        self.assertEqual(result["unconfirmed_sequences"], [2])

    def test_standalone_has_no_stream_rate_and_duplicates_are_detected(self):
        event = attempt(2, 1300, "chat", 201)
        result = summarize("chat", [event], None, [[event["message"], "1"], [event["message"], "2"]],
                           1000, {"mono": 0, "utc": 0})
        self.assertIsNone(result["durable_in_window_per_s_lower_bound"])
        self.assertEqual(result["duplicates"], 1)

    def test_old_pixels_version_not_accepted_after_fault(self):
        event = attempt(1, 1100)
        old = commit(event, 1500)
        changed = commit(event, 3300, version=2)
        result = summarize("pixels", [event], [old], [changed["value"]], 1000, {"mono": 0, "utc": 0},
                           {"mono": 3_000_000_000})
        self.assertEqual(result["rpo_absent_or_changed_sequences"], [1])

    def test_rejects_published_port_and_nonfixture_origin(self):
        fixture = object.__new__(runner.Fixture)
        fixture.proxy = {"NetworkSettings": {"Ports": {"443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18443"}]}}}
        fixture.verify_tls_origin(urlsplit("https://localhost:18443"))
        for url in ("https://localhost:8443", "https://collaboard.invalid:18443"):
            with self.assertRaises(RuntimeError):
                fixture.verify_tls_origin(urlsplit(url))
        fixture.proxy["NetworkSettings"]["Ports"]["443/tcp"].append({"HostIp": "0.0.0.0", "HostPort": "8443"})
        with self.assertRaises(RuntimeError):
            fixture.verify_tls_origin(urlsplit("https://localhost:18443"))

    def test_gateway_429_attribution_separates_cooldown_and_local_limit(self):
        fixture = object.__new__(runner.Fixture)
        fixture.edges = {"reverse-proxy": {"Id": "edge"}, "gateway": {"Id": "gateway"}}
        raw = {'edge': '"POST /api/pixels/place" 429 rid=fixture-pixels-0 up=- us=- rt=0\n',
               'gateway': '"POST /api/pixels/place" 429 rid=fixture-pixels-1 up=app us=429 rt=0.1\n'
                          '"POST /api/pixels/place" 429 rid=old-pixels-2 up=- us=- rt=0\n'}
        with patch.object(runner.HELPERS["Docker"], "call",
                          lambda _, *args, **kw: type("Result", (), {"stdout": raw[args[-1]].encode()})()):
            fixture.docker = runner.HELPERS["Docker"](None)
            self.assertEqual(fixture.access_limits("fixture", 5000), ({"fixture-pixels-0"}, {"fixture-pixels-1"}))

    def test_raw_and_k6_log_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.log"
            file.write_text('level=info msg="{\\"run\\":\\"pilot\\"}" source=console\n{"run":"other"}\n')
            self.assertEqual(list(runner.rows(file, "pilot")), [{"run": "pilot"}])

    def test_pinned_cpu_ranges(self):
        self.assertEqual(runner.cpu_set("0-2,5"), {0, 1, 2, 5})

    def test_control_keeps_mongo_names_and_separates_shared_volumes(self):
        volumes = {"a0_mongo": {}, "mongo_r3_control_data": {}, "fixture_tls": {}, "auth_data": {}}
        a = isolated(volumes, "A")["volumes"]
        a0 = isolated(volumes, "A0")["volumes"]
        self.assertEqual(set(a), {"fixture_tls", "auth_data"})
        self.assertEqual(a["auth_data"]["name"], "p4r3control_a_auth_data")
        self.assertNotEqual(a["fixture_tls"], a0["fixture_tls"])


if __name__ == "__main__":
    unittest.main()

import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location("azure_credits", Path(__file__).with_name("azure_credits.py"))
credits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(credits)
RESOURCE = ("/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/lab"
            "/providers/Microsoft.Compute/virtualMachines/collaboard-r3")


def capture(values):
    return {"resource": RESOURCE, "grain": "PT1M", "metrics": {
        name: {"interval": "PT1M", "value": [{
            "id": RESOURCE + "/providers/Microsoft.Insights/metrics/" + name,
            "name": {"value": name},
            "timeseries": [{"data": [{"timeStamp": f"2026-01-01T00:{minute:02}:00Z",
                                      "average": value if name == credits.REMAINING else 1}
                                     for minute, value in values.items()]}]}]}
        for name in credits.CORE}}


class CreditPolicy(unittest.TestCase):
    def setUp(self):
        self.gate = {"slot": "B.pixels.50.1", "protocol": "p1", "resource": RESOURCE, "status": "ADMIT",
                     "admitted_utc": "2026-01-01T00:05:00Z", "expires_utc": "2026-01-01T00:05:45Z",
                     "block_budget_seconds": 360}
        self.block = {"slot": "B.pixels.50.1", "protocol": "p1", "protocol_pass": True,
                      "started_utc": "2026-01-01T00:05:12.234Z", "finished_utc": "2026-01-01T00:07:40Z"}

    def test_debits_staleness_and_start_grace(self):
        result = credits.admit(capture({1: 80, 2: 80, 3: 80}),
                               credits.utc("2026-01-01T00:05:00Z"), 360, 60, 90)
        self.assertEqual(result["status"], "ADMIT")
        self.assertAlmostEqual(result["conservative_lower"], 73.4)
        self.assertAlmostEqual(result["block_credits_worst_case"], 14.4)

    def test_gap_and_staleness_prevent_start(self):
        now = credits.utc("2026-01-01T00:06:00Z")
        for readings in ({2: 80, 4: 80, 5: 80}, {0: 80, 1: 80}):
            self.assertEqual(credits.admit(capture(readings), now, 360, 60, 90)["status"], "PENDING_DATA")

    def test_positive_bin_can_still_hide_running_out(self):
        readings = {4: 19, 5: 18, 6: 2, 7: 10, 8: 10}
        self.assertEqual(credits.classify(capture(readings), self.gate, self.block)["status"], "NOT_VERIFIED")
        readings[6] = 0
        self.assertEqual(credits.classify(capture(readings), self.gate, self.block)["status"],
                         "EXCLUDED_CREDIT_EXHAUSTION")

    def test_verified_requires_full_coverage_and_runner_pass(self):
        readings = {minute: 60 for minute in range(4, 9)}
        self.assertEqual(credits.classify(capture(readings), self.gate, self.block)["status"], "VERIFIED")
        self.assertEqual(credits.classify(capture(readings), self.gate, dict(self.block, protocol_pass=False))["status"],
                         "EXCLUDED_PROTOCOL")
        del readings[8]
        self.assertEqual(credits.classify(capture(readings), self.gate, self.block)["status"], "NOT_VERIFIED")

    def test_wrong_scope_or_expired_gate(self):
        readings = {minute: 60 for minute in range(4, 9)}
        wrong = dict(self.gate, resource=RESOURCE.replace("11111111", "22222222"))
        late = dict(self.block, started_utc="2026-01-01T00:05:46Z")
        self.assertEqual(credits.classify(capture(readings), wrong, self.block)["status"], "NOT_VERIFIED")
        self.assertEqual(credits.classify(capture(readings), self.gate, late)["status"], "NOT_VERIFIED")


if __name__ == "__main__":
    unittest.main()

"""CPython behavior tests; the GenLayer shim is deliberately not consensus proof."""
from email.utils import formatdate
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
PAGE = "kctbh9vrtdwd"
IDS = ("8l4ygp009s5s", "brv1bkgrwx7q", "br0l2tvcx85d")
OK = "operational"
OUTAGE = "major_outage"


def fixture(*statuses):
    return {
        "page": {"id": PAGE, "updated_at": "not part of equivalence"},
        "components": [
            {"id": id_, "page_id": PAGE, "group": False, "status": status}
            for id_, status in zip(IDS, statuses or (OK, OK, OK))
        ],
    }


class Harness:
    def __init__(self):
        self.now = 1_000
        self.reads = []
        self.replies = []
        self.probes = []
        spec = importlib.util.spec_from_file_location(
            "recovery_gate", Path(__file__).resolve().parents[1] / "recovery_gate_v2.py"
        )
        identity = lambda f: f
        fake = SimpleNamespace(
            contract=SimpleNamespace(Contract=object),
            u32=int,
            u64=int,
            public=SimpleNamespace(view=identity, write=identity),
            vm=SimpleNamespace(UserError=ValueError, Return=SimpleNamespace, run_nondet=self.compare),
            nondet=SimpleNamespace(web=SimpleNamespace(request=self.request)),
        )
        self.mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"genlayer": fake}):
            spec.loader.exec_module(self.mod)
        self.mod.transaction_seconds = lambda: self.now
        self.gate = self.mod.RecoveryGate(120, 900)

    def request(self, url, *, method, headers=None):
        if url.startswith(self.mod.PROBE_URL + "?"):
            assert method == "GET"
            assert url.endswith("=" + str(self.now))
            assert headers["Cache-Control"] == "no-cache"
            if self.probes:
                return self.probes.pop(0)
            return self.probe()

        self.reads.append((url, method))
        if not self.replies:
            raise AssertionError("unexpected fetch")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return SimpleNamespace(status=status, body=body)

    def probe(self, response_status=200, *, age=b"0", secs=None, body=None):
        return SimpleNamespace(
            status=response_status,
            headers={"Date": formatdate(self.now if secs is None else secs, usegmt=True).encode(), "Age": age},
            body=self.encode({"ref": "refs/heads/main", "object": {"type": "commit", "sha": "a" * 40}} if body is None else body),
        )

    def compare(self, leader, validator):
        proposed = leader()
        if not validator(SimpleNamespace(calldata=proposed)):
            raise ValueError("test harness: disagreement")
        return proposed

    @staticmethod
    def encode(doc):
        return json.dumps(doc).encode() if isinstance(doc, dict) else doc

    def refresh(self, now, doc=None, *, validator=None, status=200):
        self.now = now
        body = self.encode(fixture() if doc is None else doc)
        self.replies = [
            (status, body),
            (status, body if validator is None else self.encode(validator)),
        ]
        self.gate.refresh()
        assert not self.replies

    def read(self, now=None):
        if now is not None:
            self.now = now
        return json.loads(self.gate.decision())


class RecoveryGateTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def test_warmup_exact_boundary_then_expiry(self):
        h = self.h
        self.assertEqual(h.read()["phase"], "UNOBSERVED")
        h.refresh(1000)
        h.refresh(1119)
        self.assertFalse(h.read()["allow"])
        self.assertEqual(h.read()["healthy_since"], 1000)
        h.refresh(1120)
        self.assertTrue(h.read(2019)["allow"])
        at_expiry = h.read(2020)
        self.assertFalse(at_expiry["allow"])
        self.assertEqual(at_expiry["phase"], "STALE")
        self.assertEqual(at_expiry["recorded_phase"], "READY")
        self.assertEqual(h.read(1119)["phase"], "STALE")
        self.assertEqual(h.reads, [(STATUS_URL, "GET")] * 6)

    def test_outage_and_restart(self):
        h = self.h
        h.refresh(1000)
        h.refresh(1120)
        h.refresh(1121, fixture(OK, OK, OUTAGE))
        self.assertEqual(h.read()["phase"], "BLOCKED")
        self.assertEqual(h.read()["healthy_since"], 0)
        h.refresh(1122)
        self.assertFalse(h.read()["allow"])
        h.refresh(1242)
        self.assertTrue(h.read()["allow"])

    def test_expired_ready_cannot_be_revived_in_one_call(self):
        h = self.h
        h.refresh(1000)
        h.refresh(1120)
        h.refresh(2020)
        self.assertEqual(h.read()["phase"], "PROBATION")
        self.assertEqual(h.read()["healthy_since"], 2020)

    def test_ready_refresh_extends_expiry(self):
        h = self.h
        h.refresh(1000)
        h.refresh(1120)
        h.refresh(1130)
        self.assertTrue(h.read(2020)["allow"])
        self.assertEqual(h.read()["expires_at"], 2030)

    def test_empty_malformed_and_duplicate_json_are_unknown(self):
        for body in (b"[]", b"{", b"\xff", b'{"page":0,"page":1}', b"x" * 262145, None):
            with self.subTest(body_type=type(body), length=len(body) if body else 0):
                self.assertEqual(self.h.mod.normalize(body), "???")

    def test_missing_duplicate_unknown_and_wrong_identity(self):
        h = self.h
        for bad_row in ({"status": "sunny"}, {"page_id": "wrong"}, {"group": True}):
            body = fixture()
            body["components"][1].update(bad_row)
            self.assertEqual(h.mod.normalize(h.encode(body)), "+?+")
        body = fixture()
        body["components"].append(dict(body["components"][0]))
        self.assertEqual(h.mod.normalize(h.encode(body)), "?++")
        body["page"]["id"] = "wrong"
        self.assertEqual(h.mod.normalize(h.encode(body)), "???")

    def test_status_classes_and_negative_precedence(self):
        h = self.h
        for tick, state in enumerate(h.mod.NON_OPERATIONAL, start=1000):
            h.refresh(tick, fixture(state, "new_status"))
            d = h.read()
            self.assertEqual(d["phase"], "BLOCKED")
            self.assertEqual(d["vector"], "-??+")

    def test_no_source_result_and_http_error_fail_closed(self):
        h = self.h
        h.refresh(1000)
        h.refresh(1120)
        h.refresh(1121, status=503)
        self.assertEqual(h.read()["phase"], "UNKNOWN")
        h.now = 1122
        h.replies = [TimeoutError(), TimeoutError()]
        h.gate.refresh()
        self.assertEqual(h.read()["healthy_since"], 0)
        self.assertFalse(h.read()["allow"])

    def test_disagreement_rejects_even_same_broad_decision(self):
        h = self.h
        h.refresh(1000)
        previous = h.read()
        with self.assertRaisesRegex(ValueError, "disagreement"):
            h.refresh(1010, fixture(OK, OK, OUTAGE), validator=fixture(OUTAGE, OK, OK))
        self.assertEqual(h.read(), previous)

    def test_metadata_changes_and_order_are_not_disagreements(self):
        h = self.h
        other = fixture()
        other["page"]["updated_at"] = "later"
        other["components"].reverse()
        other["components"].append({"id": "other", "status": OUTAGE})
        h.refresh(1000, validator=other)
        self.assertEqual(h.read()["vector"], "++++")

    def test_replay_and_clock_regression_reject_before_network(self):
        h = self.h
        h.refresh(1000)
        for timestamp in (1000, 999):
            with self.assertRaisesRegex(ValueError, "must advance"):
                h.refresh(timestamp)
        self.assertEqual(len(h.reads), 2)
        self.assertEqual(h.read(1000)["observation_count"], 1)

    def test_smoke_outage_disagrees_with_optimistic_status(self):
        h = self.h
        h.refresh(1000)
        h.refresh(1120)
        h.probes = [h.probe(503), h.probe(503)]
        h.refresh(1121)
        d = h.read()
        self.assertEqual((d["phase"], d["vector"], d["allow"]), ("CONFLICT", "+++-", False))
        self.assertEqual(d["healthy_since"], 0)
        h.refresh(1122)
        self.assertEqual(h.read()["phase"], "PROBATION")

    def test_stale_missing_or_malformed_smoke_test_cannot_open_gate(self):
        h = self.h
        h.now = 1000
        malformed = {"ref": "refs/heads/other", "object": {"type": "commit", "sha": "a" * 40}}
        missing_date = h.probe()
        missing_date.headers = {}
        for response in (h.probe(age=b"121"), h.probe(secs=819), h.probe(secs=1181),
                         h.probe(body=malformed), missing_date, h.probe(429), h.probe(404)):
            self.assertEqual(h.mod.probe_signal(response, 1000), "?")
        h.probes = [h.probe(age=b"121"), h.probe(age=b"121")]
        h.refresh(1000)
        self.assertEqual(h.read()["phase"], "UNKNOWN")
        self.assertEqual(h.read()["vector"], "+++?")

    def test_validator_cannot_ignore_probe_disagreement(self):
        h = self.h
        h.probes = [h.probe(), h.probe(503)]
        with self.assertRaisesRegex(ValueError, "disagreement"):
            h.refresh(1000)
        self.assertEqual(h.read()["observation_count"], 0)

    def test_constructor_constraints(self):
        cls = self.h.mod.RecoveryGate
        for args in ((59, 900), (3601, 9000), (120, 120), (120, 86401)):
            with self.assertRaises(ValueError):
                cls(*args)
        cls(60, 61)
        cls(3600, 86400)


if __name__ == "__main__":
    unittest.main()

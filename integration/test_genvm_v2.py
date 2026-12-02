"""GenLayer Direct Mode tests: real SDK, in-memory chain, mocked status feed."""
from datetime import datetime
from email.utils import formatdate
import json
import re
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "recovery_gate_v2.py"
URL = "https://www.githubstatus.com/api/v2/components.json"
PROBE = "https://api.github.com/repos/genlayerlabs/genlayer-project-boilerplate/git/ref/heads/main"
PAGE_ID = "kctbh9vrtdwd"
IDS = ("8l4ygp009s5s", "brv1bkgrwx7q", "br0l2tvcx85d")


def mock(vm, statuses=None, *, unrelated=None, status=200, probe_status=200, probe_age="0"):
    vm.clear_mocks()
    body = {
        "page": {"id": PAGE_ID, "updated_at": unrelated},
        "components": [
            {"id": key, "page_id": PAGE_ID, "group": False, "status": value}
            for key, value in zip(IDS, statuses or ("operational",) * 3)
        ],
    }
    vm.mock_web("^" + re.escape(URL) + "$", {"status": status, "body": json.dumps(body)})
    clock = datetime.fromisoformat(vm._datetime).timestamp()
    vm.mock_web("^" + re.escape(PROBE) + r"\?recovery_gate_observation=[0-9]+$", {"response": {
        "status": probe_status,
        "body": json.dumps({"ref": "refs/heads/main", "object": {"type": "commit", "sha": "0f" * 20}}).encode(),
        "headers": {"Date": formatdate(clock, usegmt=True).encode(), "Age": probe_age.encode()},
    }})


def test_abi(direct_vm):
    from gltest.direct.loader import load_contract_class

    methods = json.loads(load_contract_class(CONTRACT, direct_vm).__get_schema__())["methods"]
    assert set(methods) == {"refresh", "decision"}
    assert methods["decision"]["readonly"]
    assert not methods["refresh"].get("payable", False)


def test_validator_reexecution(direct_vm, direct_deploy):
    direct_vm.check_pickling = True
    gate = direct_deploy(str(CONTRACT), 120, 900)
    mock(direct_vm)
    gate.refresh()
    assert json.loads(gate.decision())["phase"] == "PROBATION"
    mock(direct_vm, unrelated="a new timestamp")
    assert direct_vm.run_validator() is True
    assert direct_vm.run_validator(leader_result="+-++") is False
    assert direct_vm.run_validator(leader_result=["+", "+", "+", "+"]) is False
    assert direct_vm.run_validator(leader_result="xxxx") is False
    assert direct_vm.run_validator(leader_error=RuntimeError("fetch failed")) is False
    mock(direct_vm, probe_status=503)
    assert direct_vm.run_validator() is False
    mock(direct_vm, ("operational", "operational", "partial_outage"))
    assert direct_vm.run_validator() is False


def test_deterministic_clock_and_recovery_lifecycle(direct_vm, direct_deploy, direct_alice):
    gate = direct_deploy(str(CONTRACT), 120, 900)
    assert json.loads(gate.decision())["phase"] == "UNOBSERVED"
    direct_vm.warp("2026-12-02T04:00:00Z")
    mock(direct_vm)
    with direct_vm.prank(direct_alice):
        gate.refresh()
    assert json.loads(gate.decision())["last_observed_at"] == 1796184000
    with direct_vm.expect_revert("observation timestamp must advance"):
        gate.refresh()
    direct_vm.warp("2026-12-02T04:01:59Z")
    gate.refresh()
    assert not json.loads(gate.decision())["allow"]
    direct_vm.warp("2026-12-02T04:02:00Z")
    gate.refresh()
    assert json.loads(gate.decision())["allow"]
    direct_vm.warp("2026-12-02T04:17:00Z")
    assert json.loads(gate.decision())["phase"] == "STALE"
    mock(direct_vm)
    gate.refresh()
    assert json.loads(gate.decision())["phase"] == "PROBATION"
    direct_vm.warp("2026-12-02T04:17:01Z")
    mock(direct_vm, ("operational", "operational", "under_maintenance"))
    gate.refresh()
    assert json.loads(gate.decision())["phase"] == "BLOCKED"
    direct_vm.warp("2026-12-02T04:17:02Z")
    mock(direct_vm, status=503)
    gate.refresh()
    assert json.loads(gate.decision())["phase"] == "UNKNOWN"


def test_http_conflict_and_expiry(direct_vm, direct_deploy):
    gate = direct_deploy(str(CONTRACT), 120, 900)
    direct_vm.warp("2026-12-02T04:00:00Z")
    mock(direct_vm, probe_status=503)
    gate.refresh()
    state = json.loads(gate.decision())
    assert state["phase"] == "CONFLICT" and state["vector"] == "+++-"
    direct_vm.warp("2026-12-02T04:00:01Z")
    mock(direct_vm, probe_age="121")
    gate.refresh()
    state = json.loads(gate.decision())
    assert state["phase"] == "UNKNOWN" and state["vector"] == "+++?"

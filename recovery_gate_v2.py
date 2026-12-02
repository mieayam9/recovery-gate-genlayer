# { "Depends": "py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0" }
"""Recovery Gate: a fail-closed, time-bounded dependency status primitive."""

import json
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone

import genlayer as gl
from genlayer import u32, u64

STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
PAGE_ID = "kctbh9vrtdwd"
COMPONENT_IDS = ("8l4ygp009s5s", "brv1bkgrwx7q", "br0l2tvcx85d")
NON_OPERATIONAL = (
    "degraded_performance", "partial_outage", "major_outage", "under_maintenance"
)
UNKNOWN_VECTOR = "???"
MAX_BODY = 262_144
POLICY = "github-public-ci/v2"
PROBE_URL = (
    "https://api.github.com/repos/genlayerlabs/genlayer-project-boilerplate"
    "/git/ref/heads/main"
)
PROBE_MAX_AGE = 120
PROBE_CLOCK_WINDOW = 180


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def normalize(body: bytes) -> str:
    """Only policy-relevant facts survive: Git, API, Actions, in that order."""
    if not isinstance(body, bytes) or len(body) > MAX_BODY:
        return UNKNOWN_VECTOR
    try:
        obj = json.loads(body.decode("utf-8"), object_pairs_hook=unique_json_object)
    except (ValueError, RecursionError):
        return UNKNOWN_VECTOR
    if not isinstance(obj, dict):
        return UNKNOWN_VECTOR
    page = obj.get("page")
    components = obj.get("components")
    if not isinstance(page, dict) or page.get("id") != PAGE_ID:
        return UNKNOWN_VECTOR
    if not isinstance(components, list):
        return UNKNOWN_VECTOR

    states = {}
    for row in components:
        if not isinstance(row, dict):
            continue
        key = row.get("id")
        if key not in COMPONENT_IDS:
            continue
        if key in states or row.get("page_id") != PAGE_ID or row.get("group") is not False:
            states[key] = "?"
            continue
        status = row.get("status")
        if status == "operational":
            states[key] = "+"
        elif status in NON_OPERATIONAL:
            states[key] = "-"
        else:
            states[key] = "?"
    return "".join(states.get(key, "?") for key in COMPONENT_IDS)


def transaction_seconds() -> int:
    # GenVM pins this metadata across leader and validators.
    stamp = datetime.now(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (stamp - epoch) // timedelta(seconds=1)


def status_observation() -> str:
    try:
        response = gl.nondet.web.request(STATUS_URL, method="GET")
        return normalize(response.body) if response.status == 200 else UNKNOWN_VECTOR
    except Exception:
        return UNKNOWN_VECTOR


def probe_signal(response, now: int) -> str:
    """Verify a fresh, usable Git-ref read without comparing volatile SHAs."""
    if response.status >= 500:
        return "-"
    if response.status != 200:
        return "?"
    body = response.body
    if not isinstance(body, bytes) or len(body) > 8192:
        return "?"
    try:
        headers = {key.lower(): val for key, val in response.headers.items()}
        stamp = parsedate_to_datetime(headers["date"].decode("ascii"))
        if stamp.tzinfo is None:
            return "?"
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        reported = (stamp - epoch) // timedelta(seconds=1)
        age = headers.get("age", b"0").decode("ascii")
        if (not age.isascii() or not age.isdigit() or len(age) > 9
            or int(age) > PROBE_MAX_AGE or abs(reported - now) > PROBE_CLOCK_WINDOW):
            return "?"
        data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_json_object)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        return "?"
    if not isinstance(data, dict) or data.get("ref") != "refs/heads/main":
        return "?"
    entry = data.get("object")
    if not isinstance(entry, dict) or entry.get("type") != "commit":
        return "?"
    sha = entry.get("sha")
    if (not isinstance(sha, str) or len(sha) != 40 or sha == "0" * 40
        or any(ch not in "0123456789abcdef" for ch in sha)):
        return "?"
    return "+"


def observe(now: int) -> str:
    status_vector = status_observation()
    # Execute from the validators, not from a GitHub Actions workflow. Neither
    # the caller nor the leader gets to supply a claim that the probe passed.
    try:
        response = gl.nondet.web.request(
            PROBE_URL + "?recovery_gate_observation=" + str(now),
            method="GET",
            headers={"Accept": "application/vnd.github+json", "Cache-Control": "no-cache"},
        )
        signal = probe_signal(response, now)
    except Exception:
        signal = "?"
    return status_vector + signal


class RecoveryGate(gl.contract.Contract):
    min_gap_secs: u32
    ttl_secs: u32
    last_observed_at: u64
    healthy_since: u64
    observation_count: u64
    last_vector: str
    phase: str

    def __init__(self, min_gap_secs: u32, ttl_secs: u32):
        if not 60 <= min_gap_secs <= 3600:
            raise gl.vm.UserError("min_gap_secs must be 60..3600")
        if not min_gap_secs < ttl_secs <= 86400:
            raise gl.vm.UserError("ttl_secs must exceed min_gap_secs and be <= 86400")
        self.min_gap_secs = min_gap_secs
        self.ttl_secs = ttl_secs
        self.last_observed_at = 0
        self.healthy_since = 0
        self.observation_count = 0
        self.last_vector = UNKNOWN_VECTOR + "?"
        self.phase = "UNOBSERVED"

    @gl.public.write
    def refresh(self) -> None:
        now = transaction_seconds()
        if self.observation_count and now <= self.last_observed_at:
            raise gl.vm.UserError("observation timestamp must advance")
        # Compare the exact vector, not just the broad decision. Validators may
        # ignore transient display metadata, but not disagree over which input failed.
        def leader():
            return observe(now)

        def validator(result):
            if not isinstance(result, gl.vm.Return):
                return False
            value = result.calldata
            if type(value) is not str or len(value) != 4:
                return False
            if any(char not in "+-?" for char in value):
                return False
            return observe(now) == value

        vector = gl.vm.run_nondet(leader, validator)
        if vector[:3] == "+++" and vector[3] == "-":
            phase, since = "CONFLICT", 0
        elif "-" in vector:
            phase, since = "BLOCKED", 0
        elif vector != "++++":
            phase, since = "UNKNOWN", 0
        elif self.phase not in ("PROBATION", "READY") or (
            now - self.last_observed_at >= self.ttl_secs
        ):
            phase, since = "PROBATION", now
        elif now - self.healthy_since >= self.min_gap_secs:
            phase, since = "READY", self.healthy_since
        else:
            phase, since = "PROBATION", self.healthy_since

        self.phase = phase
        self.healthy_since = since
        self.last_vector = vector
        self.last_observed_at = now
        self.observation_count += 1

    @gl.public.view
    def decision(self) -> str:
        """Machine-readable state; a read never fetches external data."""
        now = transaction_seconds()
        expires_at = self.last_observed_at + self.ttl_secs if self.observation_count else 0
        effective = self.phase
        if self.observation_count and not self.last_observed_at <= now < expires_at:
            effective = "STALE"
        return json.dumps({
            "allow": effective == "READY",
            "phase": effective,
            "recorded_phase": self.phase,
            "policy": POLICY,
            "component_ids": list(COMPONENT_IDS),
            "vector": self.last_vector,
            "probe_url": PROBE_URL,
            "probe_max_age_secs": PROBE_MAX_AGE,
            "probe_clock_window_secs": PROBE_CLOCK_WINDOW,
            "last_observed_at": self.last_observed_at,
            "healthy_since": self.healthy_since,
            "expires_at": expires_at,
            "min_gap_secs": self.min_gap_secs,
            "ttl_secs": self.ttl_secs,
            "observation_count": self.observation_count,
        }, sort_keys=True, separators=(",", ":"))

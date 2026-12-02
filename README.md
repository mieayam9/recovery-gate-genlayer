# Recovery Gate v2

A standalone GenLayer Intelligent Contract for deciding when to resume a
deployment after a dependency outage. The version 2 policy requires **two
different signals**: GitHub's published service status and a functional Git
reference read performed directly by GenLayer validators, outside GitHub Actions.
Two consecutive good observations, sufficiently separated in time, are required
before a release coordinator can proceed.

## What each validator verifies

1. Fetch the [GitHub Status components API](https://www.githubstatus.com/api/v2/components.json).
   This contributes three positions, in order: Git Operations, API Requests,
   and Actions. Only the pinned page and component IDs count.
2. Attempt a [GitHub REST Git reference read](https://docs.github.com/en/rest/git/refs#get-a-reference)
   for `refs/heads/main` on the public GenLayer project boilerplate. This is an
   actual request to `api.github.com`, not a second copy of the status feed or
   a job dependent on Actions. Require HTTP 200, a valid commit reference,
   a Date header within 180 seconds of the transaction time and, when present,
   an Age header of at most 120 seconds. Send `Cache-Control: no-cache` and
   attach a per-observation query value to reduce cache reuse. The commit may
   legitimately change; commit identity is not the subject of this check.
3. Independently recompute and match all four normalized positions. Display
   fields and commit hash changes do not cause disagreement, but a change from
   pass to fail/unknown in any position does. No LLM, credentials, arbitrary
   caller URLs or caller-provided test results are accepted.

The fourth position is the probe: `+` means usable recent response; `-`
means HTTP 5xx; `?` means no usable proof (for example timeout, rate limit,
missing Date, or malformed body). HTTP Date/Age are freshness signals,
not a signed proof of origin execution. Cache freshness is bounded by the
checks above, not guaranteed. The two **evidence paths** are distinct, but both
depend on GitHub; this is **not** two independent operators or a full check
of Actions job execution. Pair this primitive with a workload-specific
deployment check in production.

## Decisions

| State | What happens |
| --- | --- |
| UNOBSERVED | No observation yet. |
| PROBATION | The evidence is good once, or the observations are too close. |
| READY | Both signals are good twice, with the minimum interval and a fresh latest observation. |
| CONFLICT | Status says all three services are healthy but the functional probe returns HTTP 5xx. |
| BLOCKED | A tracked component reports non-operational, or the probe fails alongside incomplete or negative status data. |
| UNKNOWN | Status or probe cannot provide sufficient evidence, including stale or rate-limited probe data. |
| STALE | The recorded decision has expired or is ahead of the read clock. |

Only READY gives `allow: true`. Any accepted negative or unknown observation
clears the previous healthy streak. A rejected or inconclusive consensus round
does not overwrite finalized state. A consumer should require its latest
scheduled refresh to have finalized successfully, fail closed if that refresh
cannot be verified, and recheck `expires_at` against its own UTC clock before
resuming a deployment. The contract itself does not schedule jobs or deploy code.

## Try it safely

Load **recovery_gate_v2.py** as a **separate** contract in
[Studio Dev](https://studio-dev.genlayer.com/); do not upgrade a v1 instance in
place. Use test GEN, with Normal (Full Consensus) and Simulation Mode off.
The short demo below uses a 60-second minimum gap and 180-second TTL.
Use a TTL that accommodates observed finality and keeper cadence on your network.

1. Deploy with `min_gap_secs=60` and `ttl_secs=180`. After finality, read
   `decision()` in Finalized state. It should show UNOBSERVED.
2. Send `refresh()` and wait for successful finality. With healthy inputs,
   expect PROBATION and `++++`. Wait at least 60 seconds from
   `last_observed_at` and send another refresh. Read READY and `allow: true`.
3. Stop refreshing and wait until `expires_at`. The finalized read should show
   STALE and `allow: false` without any write. Repeating the same two steps
   must give PROBATION and only then READY. Do not deliberately disrupt GitHub
   to create negative evidence; use the offline fixtures.

Studio Dev is a resettable development preview, not a production deployment.
See [EVIDENCE.md](EVIDENCE.md) for the test record.

## Tests

```sh
python3 -m unittest discover -s tests -v
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
GENVM_VERSION=v0.6.0-rc16 python -m pytest -q tests integration
```

The first suite uses CPython fixtures. The integration suite uses the official
SDK in Direct Mode, including a replay of the actual validator function. Tests
cover independent probe failure, divergent validator evidence, stale or missing
headers, rate limiting, order changes, recovery gap and expiry.

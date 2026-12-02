# Verified Studio Dev run

2026-12-02 · chain 61997 · [Recovery Gate v2 contract](https://explorer-studio-dev.genlayer.com/address/0x1EB0af22f268e2Eb15dA7587D8db41FFa16B37ae).

This live run used test GEN in disposable testing accounts. Each write below
finalized successfully. Each state was read at the finalized snapshot; no
write was issued to make the state expire.

| Step | Effective phase | Allow | Observations | Last observation (UTC) | Expires (UTC) | Evidence vector |
| --- | --- | --- | ---: | --- | --- | --- |
| UNOBSERVED | UNOBSERVED | `false` | 0 | — | — | `????` |
| PROBATION | PROBATION | `false` | 1 | 04:59:38 | 05:02:38 | `++++` |
| READY | READY | `true` | 2 | 05:00:48 | 05:03:48 | `++++` |
| STALE | STALE | `false` | 2 | 05:00:48 | 05:03:48 | `++++` |
| PROBATION-after-expiry | PROBATION | `false` | 3 | 05:06:07 | 05:09:07 | `++++` |
| READY-after-expiry | READY | `true` | 4 | 05:07:18 | 05:10:18 | `++++` |

## Transactions

- [Deploy](https://explorer-studio-dev.genlayer.com/tx/0x33dff18d0a1611b47bf234e5bbde566862e85973f21928094324bd1b44de6d97): finalized successfully.
- [Refresh 1](https://explorer-studio-dev.genlayer.com/tx/0x966689784d90a476bcdeeb2760294fc9509dbade3f18b7e61c0593aa6c5bf3b2): finalized successfully.
- [Refresh 2](https://explorer-studio-dev.genlayer.com/tx/0x19e020c2d876b9b9969956d6f22ee50fb331ca4316f37af909227a937cf4a65d): finalized successfully.
- [Refresh 3](https://explorer-studio-dev.genlayer.com/tx/0xea88e6b32a1113176849325cf0f6d4185bf8802fccc2908dc8f6df6f59904940): finalized successfully.
- [Refresh 4](https://explorer-studio-dev.genlayer.com/tx/0xeeaddd35cb074f354d0c6581379b88c39703e97404d13feb1cb19a15fc5f4046): finalized successfully.

## What is not claimed

The six-state lifecycle above was observed on Studio Dev. Deliberate outages,
status/probe disagreement, malformed responses and rate-limited/stale cache
responses were tested using local fixtures, not induced against GitHub.
19 tests passed, including four GenLayer Direct Mode tests. Studio Dev can reset;
it is not a production deployment. Nothing was submitted to the Portal.

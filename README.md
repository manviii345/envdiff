# envdiff: why do staging and production serve different flags?

envdiff takes the **environment documents** of two Flagsmith environments (the JSON from `flagsmith environment document`, the same data the local-evaluation SDKs use), evaluates both with the official Flagsmith engine for the same set of users, and explains every difference: different default, different segment override, different variant weights, or different bucketing seed.

It is offline: no server access, no API key and no network calls at run time. You export the two documents once with the Flagsmith CLI or API, then run envdiff on the files. It works with self-hosted Flagsmith.

## How Flagsmith is used
- Input: `flagsmith environment document` output (environment document with feature states, segments and multivariate options).
- Evaluation: the official `flagsmith` Python SDK maps a document to an evaluation context and the official `flagsmith-flag-engine` evaluates it. envdiff does not re-implement Flagsmith's rules.

## Setup
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # flagsmith 6.7.0, flagsmith-flag-engine 11.1.2
python -m unittest discover -s tests   # 17 tests
python examples/make_examples.py       # rewrites the synthetic example documents
python -m envdiff compare examples/staging.json examples/production.json --identities examples/identities.json
```
Identities: a JSON list of `{"identifier": "...", "traits": {...}}`, or `--generate N` for N synthetic users with no traits. `--json` prints machine-readable output.

## Reading the output
For every shared flag: how many users differ and why, one worked example, and for multivariate flags the exact bucketing: hash of `[feature state key, "<environment key>_<identifier>"]` as a percentage, and the variant it lands in.
Cause labels:
- `different segment override applied`, `flag is enabled in one environment and disabled in the other`, `different configured value`, `variants, weights or order differ`.
- `same variants and weights, but users are bucketed with a different seed`: the same weights still give different users different variants, because the hash input includes ids that differ per environment. envdiff only says this after a **counterfactual replay**: it changes only the seed in environment B, re-runs the engine, and checks that A's result is reproduced.
- `UNEXPLAINED`: our own bucketing prediction disagreed with the engine, or no cause matched. Do not trust any explanation for that row.

Exit codes: 0 compared, no unexplained difference (differences are normal and are printed); 1 at least one unexplained difference; 3 refused (input not supported).

## What it refuses (fail closed)
Documents with identity overrides, segments that depend on another flag's value, feature states without a seed id, or missing top-level keys. It prints `REFUSED: ...` and exits 3 instead of guessing.

## Limits (read these)
- `examples/` are **synthetic**. Separately, `validation/` holds documents exported from a real Flagsmith server (upstream commit 5d0fdfdcd39ca1268da7b7b9a0865406c48e3630, run locally on a throwaway Postgres 16.2 without pg_trgm, audit.0015 faked) and a check that for 40 users x 5 flags x 2 environments (400 checks) envdiff's evaluation equals what the live server serves through its SDK identities endpoint: 400 checks, 0 mismatches. Reproduce with `validation/live_check.py` (local throwaway server only: it creates identities).
- That validation used one seeded project, the default hashing mode, a single setup on one machine. Hashing with `use_identity_composite_key_for_hashing` off, Flagsmith Cloud and Docker are not tested.
- Identity overrides and flag-dependent segments are not modelled. Scheduled or versioned changes and segments from outside the project are not examined.
- Results depend on the engine versions pinned above.
- Users are the list you supply; it does not read real user data.

## Demo
`demo/envdiff-demo.mp4` is a 96-second captioned demo built from real command output (not a live screen recording, no narration).

## Provenance
Written with AI assistance. Another participant (in a different track, with a different project) shared a text description of his idea, approach and test results, and his source was later read for validation only. No code was copied. Full details, limits and what is not claimed are in [PROVENANCE.md](PROVENANCE.md).

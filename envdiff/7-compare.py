"""Evaluate two environments for the same identities, diff, and explain each difference.

Evaluation uses the official flagsmith-flag-engine. Explanations are checked two ways:
 1. Our own bucketing computation (public hash function) must predict the engine's variant,
    otherwise the flag is reported as "unexplained", never guessed.
 2. A counterfactual replay: for a suspected cause, we change only that factor in
    environment B and re-run the engine. A cause is "confirmed" only if that alone removes
    the difference.
"""
from __future__ import annotations

import copy
import operator
from dataclasses import dataclass, field
from typing import Any

from flag_engine.engine import get_evaluation_result
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids

# Cause names (stable, used in tests and output)
SEGMENT_MEMBERSHIP = "segment_membership_differs"
ENABLED = "enabled_state_differs"
VALUE = "value_differs"
VARIANT_CONFIG = "variant_config_differs"
BUCKET_SEED = "bucket_seed_differs"
UNEXPLAINED = "unexplained"


@dataclass
class Served:
    enabled: bool
    value: Any
    variant: str | None
    reason: str


@dataclass
class Diff:
    flag: str
    identity: str
    a: Served
    b: Served
    causes: list[str]
    detail: dict[str, Any] = field(default_factory=dict)


def _ctx_for(base: dict[str, Any], identifier: str, traits: dict[str, Any]) -> dict[str, Any]:
    ctx = copy.deepcopy(base)
    ctx["identity"] = {"identifier": identifier, "traits": traits or {}}
    return ctx


def _identity_key(ctx: dict[str, Any]) -> str:
    ident = ctx["identity"]
    return ident.get("key") or f"{ctx['environment']['key']}_{ident['identifier']}"


def _served(result: dict[str, Any], name: str) -> Served | None:
    f = result["flags"].get(name)
    if f is None:
        return None
    return Served(f["enabled"], f["value"], f.get("variant"), f["reason"])


def _effective_feature(ctx: dict[str, Any], result: dict[str, Any], name: str):
    """Feature context that actually served this flag (segment override or default)."""
    reason = result["flags"][name]["reason"]
    if reason.startswith("TARGETING_MATCH; segment="):
        seg_name = reason.split("segment=", 1)[1]
        for seg in ctx.get("segments", {}).values():
            if seg["name"] == seg_name:
                for ov in seg.get("overrides") or []:
                    if ov["name"] == name:
                        return ov, seg_name
    return ctx["features"][name], None


def _variant_signature(fc: dict[str, Any]):
    # Compare relative order, not absolute priority numbers: priorities come from database ids,
    # which always differ between environments even when the configuration is identical.
    ordered = sorted(fc.get("variants") or [], key=operator.itemgetter("priority"))
    return [(v.get("key"), v["value"], v["weight"]) for v in ordered]


def predict_variant(fc: dict[str, Any], identity_key: str):
    """Our own reimplementation of multivariate selection, used to cross-check the engine."""
    variants = fc.get("variants")
    if not variants:
        return None, None
    pct = get_hashed_percentage_for_object_ids([fc["key"], identity_key])
    start = 0.0
    for v in sorted(variants, key=operator.itemgetter("priority")):
        limit = v["weight"] + start
        if start <= pct < limit:
            return v["value"], pct
        start = limit
    return fc["value"], pct  # not in any variant's range: the default (control) value


def _same_served(x: Served, y: Served) -> bool:
    return x.enabled == y.enabled and x.value == y.value and x.variant == y.variant


def _replay_with_seed_aligned(ctx_a, res_a, ctx_b, name):
    """Counterfactual: give env B the feature-state key and identity key that env A used."""
    fc_a, _ = _effective_feature(ctx_a, res_a, name)
    b = copy.deepcopy(ctx_b)
    b["features"][name]["key"] = fc_a["key"]
    for seg in b.get("segments", {}).values():
        for ov in seg.get("overrides") or []:
            if ov["name"] == name:
                ov["key"] = fc_a["key"]
    b["identity"]["key"] = _identity_key(ctx_a)
    return get_evaluation_result(b)


def compare(
    base_a: dict[str, Any],
    base_b: dict[str, Any],
    identities: list[dict[str, Any]],
):
    """Returns (diffs, summary). Raises nothing for unexplained diffs; they are reported."""
    names_a = set(base_a["features"])
    names_b = set(base_b["features"])
    shared = sorted(names_a & names_b)
    only_a = sorted(names_a - names_b)
    only_b = sorted(names_b - names_a)

    diffs: list[Diff] = []
    compared = 0
    for ident in identities:
        ctx_a = _ctx_for(base_a, ident["identifier"], ident.get("traits", {}))
        ctx_b = _ctx_for(base_b, ident["identifier"], ident.get("traits", {}))
        res_a = get_evaluation_result(ctx_a)
        res_b = get_evaluation_result(ctx_b)
        for name in shared:
            compared += 1
            sa, sb = _served(res_a, name), _served(res_b, name)
            if _same_served(sa, sb):
                continue
            causes, detail = _explain(ctx_a, res_a, ctx_b, res_b, name, sa, sb)
            diffs.append(Diff(name, ident["identifier"], sa, sb, causes, detail))
    summary = {
        "identities": len(identities),
        "shared_flags": shared,
        "only_in_a": only_a,
        "only_in_b": only_b,
        "comparisons": compared,
        "differences": len(diffs),
        "unexplained": sum(1 for d in diffs if UNEXPLAINED in d.causes),
    }
    return diffs, summary


def _explain(ctx_a, res_a, ctx_b, res_b, name, sa: Served, sb: Served):
    causes: list[str] = []
    detail: dict[str, Any] = {}

    segs_a = sorted(s["name"] for s in res_a["segments"])
    segs_b = sorted(s["name"] for s in res_b["segments"])
    fc_a, seg_a = _effective_feature(ctx_a, res_a, name)
    fc_b, seg_b = _effective_feature(ctx_b, res_b, name)
    detail["served_by"] = {"a": seg_a or "environment default", "b": seg_b or "environment default"}

    if seg_a != seg_b:
        causes.append(SEGMENT_MEMBERSHIP)
        detail["segments"] = {"a": segs_a, "b": segs_b}

    if fc_a["enabled"] != fc_b["enabled"] and sa.enabled != sb.enabled:
        causes.append(ENABLED)

    # Bucketing: only meaningful when both sides serve from a feature with variants.
    va, vb = fc_a.get("variants"), fc_b.get("variants")
    if va or vb:
        sig_a, sig_b = _variant_signature(fc_a), _variant_signature(fc_b)
        # cross-check our prediction against the engine on both sides
        for label, fc, ctx, served in (("a", fc_a, ctx_a, sa), ("b", fc_b, ctx_b, sb)):
            pred, pct = predict_variant(fc, _identity_key(ctx))
            if fc.get("variants"):
                detail[f"bucket_{label}"] = {"seed_key": fc["key"], "identity_key": _identity_key(ctx), "percentile": round(pct, 4), "value": pred}
                if pred != served.value:
                    causes.append(UNEXPLAINED)
                    detail["note"] = f"own bucketing prediction ({pred!r}) disagrees with the value the engine served ({served.value!r}) in env {label}"
                    return causes, detail
        if sig_a != sig_b:
            causes.append(VARIANT_CONFIG)
        elif fc_a["key"] != fc_b["key"] or _identity_key(ctx_a) != _identity_key(ctx_b):
            # Same variants and weights, different seed. Confirm by counterfactual replay.
            replay = _replay_with_seed_aligned(ctx_a, res_a, ctx_b, name)
            rb = _served(replay, name)
            if rb is not None and _same_served(sa, rb):
                causes.append(BUCKET_SEED)
                detail["seed_counterfactual"] = "aligning only the feature-state key and identity key in B reproduces A"
            else:
                detail["seed_counterfactual"] = "aligning the seed did not remove the difference"

    if not va and not vb and sa.value != sb.value:
        causes.append(VALUE)

    if not causes:
        causes.append(UNEXPLAINED)
    return causes, detail

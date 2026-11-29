from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict

from . import compare as C
from .loader import Unsupported, load_document, to_context

PLAIN = {
    C.SEGMENT_MEMBERSHIP: "different segment override applied",
    C.ENABLED: "flag is enabled in one environment and disabled in the other",
    C.VALUE: "different configured value",
    C.VARIANT_CONFIG: "variants, weights or order differ between environments",
    C.BUCKET_SEED: "same variants and weights, but users are bucketed with a different seed (feature-state key and environment key)",
    C.UNEXPLAINED: "UNEXPLAINED: not reproduced by our checks, do not trust any explanation",
}


def load_identities(args) -> list[dict]:
    if args.identities:
        try:
            with open(args.identities, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            raise Unsupported(f"{args.identities}: cannot read identities ({exc})") from exc
        if not isinstance(data, list) or not all(isinstance(x, dict) and "identifier" in x for x in data):
            raise Unsupported("identities file must be a JSON list of {identifier, traits?} objects")
        return data
    return [{"identifier": f"user_{i:03d}"} for i in range(args.generate)]


def render_text(diffs, summary, name_a, name_b) -> str:
    out = []
    out.append(f"Compared {name_a} (A) and {name_b} (B) for {summary['identities']} identities, "
               f"{len(summary['shared_flags'])} shared flags.")
    for label, names in (("only in A", summary["only_in_a"]), ("only in B", summary["only_in_b"])):
        if names:
            out.append(f"Not compared ({label}): {', '.join(names)}")
    out.append(f"Differences: {summary['differences']} of {summary['comparisons']} checks. "
               f"Unexplained: {summary['unexplained']}.")
    by_flag = defaultdict(list)
    for d in diffs:
        by_flag[d.flag].append(d)
    for flag in summary["shared_flags"]:
        ds = by_flag.get(flag, [])
        n = summary["identities"]
        out.append("")
        out.append(f"[{flag}] {len(ds)} of {n} identities differ")
        if not ds:
            continue
        counts = Counter(c for d in ds for c in d.causes)
        for cause, k in counts.most_common():
            out.append(f"  - {k} users: {PLAIN[cause]}")
        ex = ds[0]
        out.append(f"  example {ex.identity}: A serves enabled={ex.a.enabled} value={ex.a.value!r} variant={ex.a.variant}; "
                   f"B serves enabled={ex.b.enabled} value={ex.b.value!r} variant={ex.b.variant}")
        for side in ("a", "b"):
            bk = ex.detail.get(f"bucket_{side}")
            if bk:
                out.append(f"    bucket {side.upper()}: hash of [{bk['seed_key']}, {bk['identity_key']}] = {bk['percentile']}% -> value {bk['value']!r}")
        if "seed_counterfactual" in ex.detail:
            out.append(f"    check: {ex.detail['seed_counterfactual']}")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="envdiff", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare", help="compare two environment documents")
    c.add_argument("env_a")
    c.add_argument("env_b")
    c.add_argument("--identities", help="JSON list of {identifier, traits?}")
    c.add_argument("--generate", type=int, default=40, help="generate N identities when no file is given")
    c.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        doc_a, doc_b = load_document(args.env_a), load_document(args.env_b)
        identities = load_identities(args)
        diffs, summary = C.compare(to_context(doc_a), to_context(doc_b), identities)
    except Unsupported as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps({"summary": summary, "differences": [d.__dict__ | {"a": d.a.__dict__, "b": d.b.__dict__} for d in diffs]}, indent=2, default=str))
    else:
        print(render_text(diffs, summary, doc_a["name"], doc_b["name"]))
    return 1 if summary["unexplained"] else 0


if __name__ == "__main__":
    sys.exit(main())

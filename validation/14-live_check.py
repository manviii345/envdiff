"""Ground-truth check against a LOCAL throwaway Flagsmith server (never run this against a real one:
it creates identities). For each user and flag, compare what envdiff evaluates from the exported
environment document with what the live server actually serves via the SDK identities endpoint.
Usage: python validation/live_check.py http://127.0.0.1:8123 keys.json docs_dir"""
import json, sys, urllib.request
sys.path.insert(0, ".")
from envdiff import compare as C
from envdiff.loader import load_document, to_context

base, keys_path, docs = sys.argv[1:4]
keys = json.load(open(keys_path))
ids = json.load(open("examples/identities.json"))
bad = total = 0
for env, k in keys.items():
    ctx = to_context(load_document(f"{docs}/real_{env}.json"))
    for ident in ids:
        body = json.dumps({"identifier": ident["identifier"],
                           "traits": [{"trait_key": a, "trait_value": b} for a, b in ident["traits"].items()]}).encode()
        req = urllib.request.Request(base + "/api/v1/identities/", data=body, method="POST",
                                     headers={"X-Environment-Key": k["client_key"], "Content-Type": "application/json"})
        live = {f["feature"]["name"]: (f["enabled"], f["feature_state_value"]) for f in json.load(urllib.request.urlopen(req, timeout=30))["flags"]}
        res = C.get_evaluation_result(C._ctx_for(ctx, ident["identifier"], ident["traits"]))
        for name, (en, val) in live.items():
            total += 1
            f = res["flags"][name]
            if (f["enabled"], f["value"]) != (en, val):
                bad += 1
                print("MISMATCH", env, ident["identifier"], name, "live", (en, val), "envdiff", (f["enabled"], f["value"]))
print(f"{total} checks, {bad} mismatches")
sys.exit(1 if bad else 0)

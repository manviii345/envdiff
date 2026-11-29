"""Writes two SYNTHETIC environment documents (staging, production) in the shape of
`flagsmith environment document`. They are hand-made for the demo and tests; they are not
exported from a real Flagsmith server."""
import json, os, uuid

def fs(name, fid, enabled, value, dj, mv=None, seg_priority=None):
    d = {"feature": {"id": fid, "name": name}, "enabled": enabled, "feature_state_value": value,
         "featurestate_uuid": str(uuid.UUID(int=dj)), "django_id": dj,
         "multivariate_feature_state_values": mv or []}
    if seg_priority is not None:
        d["feature_segment"] = {"priority": seg_priority}
    return d

def mv(i, key, value, pct):
    return {"id": i, "multivariate_feature_option": {"value": value, "key": key},
            "mv_fs_value_uuid": str(uuid.UUID(int=i)), "percentage_allocation": pct}

def env(api_key, name, base, new_checkout_dj, dark, banner, beta_override):
    segs = [{"id": 1, "name": "pro_users",
             "rules": [{"type": "ALL", "conditions": [], "rules": [
                 {"type": "ANY", "conditions": [{"operator": "EQUAL", "property_": "plan", "value": "pro"}], "rules": []}]}],
             "feature_states": [fs("beta_panel", 4, True, "", base + 90, seg_priority=1)] if beta_override else []}]
    states = [
        fs("new_checkout", 1, True, "old", new_checkout_dj,
           mv=[mv(base + 1, "variant_a", "new_a", 50), mv(base + 2, "variant_b", "new_b", 25)]),
        fs("dark_mode", 2, dark, "", base + 10),
        fs("banner_text", 3, True, banner, base + 11),
        fs("beta_panel", 4, False, "", base + 12),
        fs("stable_flag", 5, True, "x", base + 13),
    ]
    return {"api_key": api_key, "name": name, "updated_at": "2026-11-27T00:00:00Z",
            "feature_states": states, "identity_overrides": [], "project": {"segments": segs}}

here = os.path.dirname(__file__)
staging = env("stg_key_111", "staging", 100, 101, True, "Welcome", True)
prod = env("prd_key_222", "production", 200, 201, False, "Welcome back", False)
prod["feature_states"].append(fs("prod_only_flag", 9, True, "", 299))
for fn, d in (("staging.json", staging), ("production.json", prod)):
    json.dump(d, open(os.path.join(here, fn), "w"), indent=2)
ids = [{"identifier": f"user_{i:03d}", "traits": {"plan": "pro" if i % 4 == 0 else "free"}} for i in range(40)]
json.dump(ids, open(os.path.join(here, "identities.json"), "w"), indent=2)
print("written")

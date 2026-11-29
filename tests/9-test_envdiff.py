import copy, io, json, os, sys, tempfile, unittest, uuid
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envdiff import compare as C
from envdiff.cli import main
from envdiff.loader import Unsupported, to_context, validate_document


def fs(name, fid, enabled, value, dj, mv=None, prio=None):
    d = {"feature": {"id": fid, "name": name}, "enabled": enabled, "feature_state_value": value,
         "featurestate_uuid": str(uuid.UUID(int=dj)), "django_id": dj,
         "multivariate_feature_state_values": mv or []}
    if prio is not None:
        d["feature_segment"] = {"priority": prio}
    return d


def mvv(i, key, value, pct):
    return {"id": i, "multivariate_feature_option": {"value": value, "key": key},
            "mv_fs_value_uuid": str(uuid.UUID(int=i)), "percentage_allocation": pct}


def pro_segment(states):
    return {"id": 1, "name": "pro",
            "rules": [{"type": "ALL", "conditions": [], "rules": [
                {"type": "ANY", "conditions": [{"operator": "EQUAL", "property_": "plan", "value": "pro"}], "rules": []}]}],
            "feature_states": states}


def doc(api_key, name, states, segments=None):
    return {"api_key": api_key, "name": name, "feature_states": states,
            "identity_overrides": [], "project": {"segments": segments or []}}


def users(n=40, pro_every=4):
    return [{"identifier": f"u{i}", "traits": {"plan": "pro" if i % pro_every == 0 else "free"}} for i in range(n)]


def run(a, b, ids=None):
    return C.compare(to_context(a), to_context(b), ids or users())


class Plain(unittest.TestCase):
    def test_identical_environments_have_no_differences(self):
        a = doc("ka", "A", [fs("f", 1, True, "x", 10)])
        b = doc("kb", "B", [fs("f", 1, True, "x", 20)])
        diffs, summary = run(a, b)
        self.assertEqual(diffs, [])
        self.assertEqual(summary["differences"], 0)

    def test_enabled_difference(self):
        a = doc("ka", "A", [fs("f", 1, True, "", 10)])
        b = doc("kb", "B", [fs("f", 1, False, "", 20)])
        diffs, summary = run(a, b)
        self.assertEqual(summary["differences"], 40)
        self.assertTrue(all(d.causes == [C.ENABLED] for d in diffs))

    def test_value_difference(self):
        a = doc("ka", "A", [fs("f", 1, True, "x", 10)])
        b = doc("kb", "B", [fs("f", 1, True, "y", 20)])
        diffs, _ = run(a, b)
        self.assertTrue(all(d.causes == [C.VALUE] for d in diffs))

    def test_segment_override_only_in_one_environment(self):
        a = doc("ka", "A", [fs("f", 1, False, "", 10)], [pro_segment([fs("f", 1, True, "", 11, prio=1)])])
        b = doc("kb", "B", [fs("f", 1, False, "", 20)], [pro_segment([])])
        diffs, summary = run(a, b)
        self.assertEqual(summary["differences"], 10)  # users 0,4,...,36 are pro
        self.assertTrue(all(C.SEGMENT_MEMBERSHIP in d.causes for d in diffs))
        self.assertTrue(all(d.identity in {f"u{i}" for i in range(0, 40, 4)} for d in diffs))

    def test_flag_in_one_environment_is_listed_not_compared(self):
        a = doc("ka", "A", [fs("f", 1, True, "", 10), fs("extra", 2, True, "", 11)])
        b = doc("kb", "B", [fs("f", 1, True, "", 20)])
        _, summary = run(a, b)
        self.assertEqual(summary["only_in_a"], ["extra"])
        self.assertEqual(summary["shared_flags"], ["f"])


def mv_doc(api_key, name, base, weights=(50, 25), order=(1, 2)):
    keys = ["va", "vb"]
    mv = [mvv(base + order[i], keys[i], f"val_{keys[i]}", weights[i]) for i in range(2)]
    return doc(api_key, name, [fs("exp", 1, True, "ctl", base, mv=mv)])


class Multivariate(unittest.TestCase):
    def test_same_config_different_seed_is_explained_by_bucketing(self):
        diffs, summary = run(mv_doc("ka", "A", 100), mv_doc("kb", "B", 200))
        self.assertGreater(summary["differences"], 0)
        self.assertEqual(summary["unexplained"], 0)
        self.assertTrue(all(d.causes == [C.BUCKET_SEED] for d in diffs))

    def test_bucket_prediction_matches_engine_for_every_served_user(self):
        a = to_context(mv_doc("ka", "A", 100))
        for ident in users():
            ctx = C._ctx_for(a, ident["identifier"], ident["traits"])
            res = C.get_evaluation_result(ctx)
            pred, _ = C.predict_variant(ctx["features"]["exp"], C._identity_key(ctx))
            self.assertEqual(pred, res["flags"]["exp"]["value"])

    def test_different_weights_reported_as_config_difference(self):
        diffs, _ = run(mv_doc("ka", "A", 100, weights=(50, 25)), mv_doc("kb", "B", 200, weights=(10, 10)))
        self.assertTrue(diffs)
        self.assertTrue(all(C.VARIANT_CONFIG in d.causes for d in diffs))

    def test_different_variant_order_is_a_config_difference(self):
        a = mv_doc("ka", "A", 100)
        b = mv_doc("kb", "B", 200)
        # swap which variant comes first in B
        for v in b["feature_states"][0]["multivariate_feature_state_values"]:
            v["id"] = 200 + (2 if v["multivariate_feature_option"]["key"] == "va" else 1)
        diffs, _ = run(a, b)
        self.assertTrue(any(C.VARIANT_CONFIG in d.causes for d in diffs))

    def test_same_ids_scale_changes_nothing(self):
        # different absolute ids but the same relative order must not count as a config difference
        a = mv_doc("ka", "A", 100)
        b = mv_doc("kb", "B", 5000)
        diffs, _ = run(a, b)
        self.assertFalse(any(C.VARIANT_CONFIG in d.causes for d in diffs))

    def test_prediction_disagreement_fails_closed(self):
        real = C.predict_variant
        try:
            C.predict_variant = lambda fc, key: ("wrong", 1.0)
            diffs, summary = run(mv_doc("ka", "A", 100), mv_doc("kb", "B", 200))
        finally:
            C.predict_variant = real
        self.assertGreater(summary["unexplained"], 0)
        self.assertTrue(all(C.UNEXPLAINED in d.causes for d in diffs))


class Refusals(unittest.TestCase):
    def test_identity_overrides_refused(self):
        d = doc("k", "A", [fs("f", 1, True, "", 10)])
        d["identity_overrides"] = [{"identifier": "u1"}]
        with self.assertRaises(Unsupported):
            validate_document(d)

    def test_missing_seed_refused(self):
        d = doc("k", "A", [fs("f", 1, True, "", 10)])
        del d["feature_states"][0]["django_id"], d["feature_states"][0]["featurestate_uuid"]
        with self.assertRaises(Unsupported):
            validate_document(d)

    def test_segment_depending_on_flag_refused(self):
        seg = pro_segment([])
        seg["rules"][0]["rules"][0]["conditions"][0]["property_"] = "$.flags.other.enabled"
        with self.assertRaises(Unsupported):
            validate_document(doc("k", "A", [fs("f", 1, True, "", 10)], [seg]))

    def test_missing_top_level_keys_refused(self):
        with self.assertRaises(Unsupported):
            validate_document({"name": "x"})


class Cli(unittest.TestCase):
    def _write(self, d, name, tmp):
        p = os.path.join(tmp, name)
        with open(p, "w") as fh:
            json.dump(d, fh)
        return p

    def test_cli_exit_codes_and_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._write(mv_doc("ka", "A", 100), "a.json", tmp)
            b = self._write(mv_doc("kb", "B", 200), "b.json", tmp)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["compare", a, b, "--generate", "10"])
            self.assertEqual(code, 0)
            self.assertIn("Unexplained: 0", out.getvalue())
            bad = self._write({"name": "x"}, "bad.json", tmp)
            err = io.StringIO()
            with redirect_stderr(err):
                code = main(["compare", bad, b])
            self.assertEqual(code, 3)
            self.assertIn("REFUSED", err.getvalue())

    def test_cli_json_output_parses(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._write(mv_doc("ka", "A", 100), "a.json", tmp)
            b = self._write(mv_doc("kb", "B", 200), "b.json", tmp)
            out = io.StringIO()
            with redirect_stdout(out):
                main(["compare", a, b, "--generate", "5", "--json"])
            data = json.loads(out.getvalue())
            self.assertIn("summary", data)


if __name__ == "__main__":
    unittest.main()

import copy
import unittest
from worker_brief import FIELDS, render


def fixture():
    row = {"text": "selected\nstatement", "source": {"path": "plans/demo/progress.md", "line_start": 3, "sha256": "b" * 64}, "authority": "asserted"}
    return {"schema_version": "specmesh.project-state.v1", "state": "observed", "baseline": {"observed_head": "a" * 40, "expected_head": "a" * 40, "head_matches": True}, "task": {"path": "plans/demo", "state": "selected"}, "issues": [], **{key: [copy.deepcopy(row)] for key in FIELDS}}


class BriefTest(unittest.TestCase):
    def test_observed(self):
        text, safe = render(fixture())
        self.assertTrue(safe)
        self.assertIn("selected statement", text)
        self.assertIn("plans/demo/progress.md:3", text)
        self.assertIn("not execution authority", text)
    def test_unresolved(self):
        for state in ("unknown", "blocked", "ambiguous"):
            v = fixture()
            v["state"] = state
            self.assertFalse(render(v)[1])
        v = fixture()
        v["baseline"]["expected_head"] = "c" * 40
        self.assertFalse(render(v)[1])
    def test_bounded(self):
        v = fixture()
        for key in FIELDS:
            v[key] *= 10
            v[key][0]["text"] = "x" * 300
        v["issues"] = [{"code": "warning", "message": "more"}] * 10
        text, _ = render(v)
        self.assertLessEqual(len(text.splitlines()), 60)
        self.assertIn("omitted", text)
        self.assertIn("more issues", text)
        self.assertNotIn("x" * 300, text)
    def test_reject_schema(self):
        with self.assertRaises(ValueError):
            render({})


if __name__ == "__main__":
    unittest.main()

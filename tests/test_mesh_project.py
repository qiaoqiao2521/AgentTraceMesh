"""Cross-component contract; synthetic source/history only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mesh


class MeshProjectTests(unittest.TestCase):
    def fixture(self, root):
        root.mkdir()
        (root / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")

    def history(self, root):
        def item(path, scope="project"):
            return {"path": path, "scope": scope, "signals": ["tool_record"],
                    "ref_count": 1, "refs": [{"store_key": "fixture", "session_id": "abc&<>",
                                             "signal": "tool_record"}]}
        return {"demo": False, "coverage": {"readable_stores": 1}, "project": {
            "id": mesh.project_id(root), "recordings": 2,
            "files": [item("app.py"), item("old.py"), item("app.py", "remote")]}}

    def test_fresh_repository_does_not_touch_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            self.fixture(root)
            output = Path(tmp) / "view"
            before = (root / "app.py").read_bytes()
            with patch.object(mesh, "read_history", side_effect=AssertionError("private read")):
                view = mesh.build(root, output, no_model=True)
            self.assertEqual(view["history"]["status"], "not_requested")
            self.assertEqual([f["path"] for f in view["current_files"]], ["app.py"])
            self.assertTrue((output / "architecture/index.html").is_file())
            self.assertEqual(json.loads((output / "mesh.json").read_text()), view)
            self.assertEqual((root / "app.py").read_bytes(), before)
            self.assertEqual(list(root.iterdir()), [root / "app.py"])

    def test_exact_history_join_does_not_elevate_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            self.fixture(root)
            output = Path(tmp) / "view"
            with patch.object(mesh, "read_history", return_value=self.history(root)):
                view = mesh.build(root, output, with_history=True, no_model=True)
            history = view["history"]
            self.assertEqual(history["matched_paths"], 1)
            self.assertEqual(history["outside_scope_count"], 1)
            self.assertEqual(history["unmatched_paths"][0]["path"], "old.py")
            self.assertEqual(view["current_files"][0]["historical"]["authority"],
                             "historical_path_candidate_not_current_verification")
            self.assertEqual(view["check_summary"]["check_status_counts"], {})
            self.assertIn("session=abc%26%3C%3E", (output / "index.html").read_text())

    def test_missing_history_is_unknown_and_wrong_id_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            self.fixture(root)
            with patch.object(mesh, "read_history", return_value=None):
                view = mesh.build(root, Path(tmp) / "view", with_history=True, no_model=True)
            self.assertEqual(view["history"]["status"], "unavailable")
            wrong = self.history(Path(tmp) / "another")
            with patch.object(mesh, "read_history", return_value=wrong):
                with self.assertRaisesRegex(ValueError, "identity_mismatch"):
                    mesh.build(root, Path(tmp) / "wrong", with_history=True, no_model=True)
            self.assertFalse((Path(tmp) / "wrong").exists())

    def test_output_is_new_and_outside_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            self.fixture(root)
            for output in (root / "report", root, Path(tmp)):
                with self.assertRaises(ValueError):
                    mesh.build(root, output, no_model=True)

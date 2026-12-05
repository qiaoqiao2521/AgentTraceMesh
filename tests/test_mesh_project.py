"""Cross-component contract; synthetic source/history only."""
import json
import sqlite3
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

    def test_history_join_from_actual_read_only_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"source"
            self.fixture(root)
            db=Path(tmp)/"fixture.sqlite"
            footprint={"local":[{"path":"app.py","source":"tool","confidence":"high","edit_count":1}]}
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE sessions(id TEXT,title TEXT,cwd TEXT,start_ts_ms INT,end_ts_ms INT,tokens_total INT,files_touched_json TEXT)")
                conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                             ("abc","fixture",str(root),1,2,100,json.dumps(footprint)))
            before=db.read_bytes()
            store={"kind":"indexed","source":"codex","slot":"","store_key":"fixture","label":"Fixture",
                   "db_path":str(db),"origin_path":str(db),"is_archive":False}
            with patch("history_core.project_assets.discover_omni_stores",return_value=[store]):
                view=mesh.build(root,Path(tmp)/"view",with_history=True,no_model=True)
            self.assertEqual(view["history"]["matched_paths"],1)
            self.assertEqual(view["current_files"][0]["historical"]["ref_count"],1)
            self.assertEqual(db.read_bytes(),before)

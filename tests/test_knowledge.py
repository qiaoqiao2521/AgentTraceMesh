import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from history_core import problem_cases as pc
from history_core.knowledge import (FIELD, catalog, change_lifecycle, observe_receipt,
                                    record_stage, revision)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cases = self.root / "cases"
        self.examples = self.root / "examples"
        self.examples.mkdir()
        patcher = patch.object(pc, "EXAMPLE_DIRECTORY", self.examples)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, identity="a", title="灯光修复"):
        return pc.save_case(self.cases, {"id": identity, "title": title})

    def recall(self):
        return pc.recall_cases(self.cases, query="灯光")

    def test_lifecycle_preserves_evidence_and_excludes_archived(self):
        original = self.save()["case"]
        self.save("b", "灯光后继")
        rev = revision(original)
        change_lifecycle(self.cases, "a", "pin", reason="重要案例")
        with self.assertRaisesRegex(ValueError, "unpin"):
            change_lifecycle(self.cases, "a", "archive", reason="完成")
        change_lifecycle(self.cases, "a", "unpin", reason="允许归档")
        change_lifecycle(self.cases, "a", "supersede", reason="由新方法替代", successor="b")
        self.assertEqual([i["id"] for i in self.recall()["items"]], ["b"])
        shown = pc.get_case(self.cases, "a")["case"]
        self.assertEqual(revision(shown), rev)
        self.assertEqual(shown[FIELD]["superseded_by"], "b")
        with self.assertRaisesRegex(ValueError, "restore"):
            self.save("a", "改写归档")
        change_lifecycle(self.cases, "a", "restore", reason="重新适用")
        self.assertEqual(len(self.recall()["items"]), 2)
        self.assertEqual(len(pc.get_case(self.cases, "a")["case"][FIELD]["transitions"]), 4)

    def test_reuse_funnel_and_revision(self):
        original = self.save()["case"]
        rev = revision(original)
        receipt = self.recall()
        self.assertEqual(receipt["items"][0]["case_revision"], rev)
        self.assertIsNone(catalog(self.cases)["rates"]["application"])
        self.assertEqual(observe_receipt(self.cases, "task-1", receipt)["items"][0]["status"], "offered")
        self.assertEqual(observe_receipt(self.cases, "task-1", receipt)["items"][0]["status"], "unchanged")
        self.assertEqual(catalog(self.cases)["counts"]["applied"], 0)
        with self.assertRaisesRegex(ValueError, "transition"):
            record_stage(self.cases, "task-1", "a", rev, "applied", evidence="commit:1")
        for stage, evidence in (("reviewed", "session:1#2"), ("applied", "commit:1"), ("validated", "test:passed")):
            self.assertTrue(record_stage(self.cases, "task-1", "a", rev, stage, evidence=evidence)["changed"])
            self.assertFalse(record_stage(self.cases, "task-1", "a", rev, stage, evidence=evidence)["changed"])
        observe_receipt(self.cases, "task-2", receipt)
        record_stage(self.cases, "task-2", "a", rev, "reviewed", evidence="session:2#1")
        record_stage(self.cases, "task-2", "a", rev, "rejected", evidence="different environment")
        stats = catalog(self.cases)
        self.assertEqual(stats["counts"], dict(offered=2,reviewed=2,applied=1,rejected=1,validated=1,failed=0))
        self.assertEqual(stats["rates"]["application"], 0.5)
        self.assertEqual(stats["tracked_tasks"], 2)
        self.assertEqual(revision(pc.get_case(self.cases, "a")["case"]), rev)
        self.save("a", "灯光更新")
        self.assertEqual(catalog(self.cases)["counts"]["offered"], 2)
        self.assertEqual(observe_receipt(self.cases, "task-3", receipt)["items"][0]["status"], "error")
        self.assertNotIn("task-1", (self.cases / "a.json").read_text())

    def test_generated_updates_preserve_accounting_and_pins(self):
        draft = {"id":"a","title":"灯光草稿"}
        first = pc.save_generated_cases(self.cases, {"cases":[draft]})
        self.assertEqual(first["saved"], 1)
        receipt = self.recall()
        observe_receipt(self.cases, "task-1", receipt)
        self.assertEqual(pc.get_case(self.cases, "a")["interpretation"], "rule_derived_draft")
        updated = pc.save_generated_cases(self.cases, {"cases":[dict(draft, title="灯光新草稿")]})
        self.assertEqual(updated["updated"], 1)
        self.assertEqual(catalog(self.cases)["counts"]["offered"], 1)
        change_lifecycle(self.cases, "a", "pin", reason="人工保护")
        report = pc.save_generated_cases(self.cases, {"cases":[dict(draft,title="灯光又改")]})
        self.assertEqual(report["protected"], 1)
        self.assertEqual(pc.get_case(self.cases, "a")["case"]["title"], "灯光新草稿")

    def test_legacy_read_is_read_only_and_metadata_protected(self):
        self.cases.mkdir()
        path = self.cases / "a.json"
        path.write_text(json.dumps({"id":"a","title":"灯光旧案例"}))
        before = path.read_bytes()
        self.assertIsNone(catalog(self.cases)["items"][0]["created_at"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(self.recall()["items"]), 1)
        self.assertEqual(path.read_bytes(), before)
        change_lifecycle(self.cases, "a", "pin", reason="保存")
        self.assertIsNone(pc.get_case(self.cases, "a")["case"][FIELD]["created_at"])
        data = pc.get_case(self.cases, "a")["case"]
        data[FIELD] = {"status":"archived"}
        pc.save_case(self.cases, data)
        self.assertTrue(pc.get_case(self.cases, "a")["case"][FIELD]["pinned"])

    def test_context_receipt_preserves_case_revision(self):
        from history_core.context_gap import _candidates
        self.save()
        recalled = self.recall()["items"][0]
        candidate = _candidates([recalled], "case")[0]
        self.assertEqual(candidate["case_revision"], recalled["case_revision"])
        self.assertEqual(candidate["case_origin"], "local")
        replay = _candidates([candidate], "case")[0]
        self.assertEqual(replay["case_origin"], "local")
        receipt = {"schema_version":"history.context-gap.v1","gaps":[{"candidates":[replay]}]}
        self.assertEqual(observe_receipt(self.cases, "task-2", receipt)["items"][0]["status"], "offered")
        self.assertEqual(catalog(self.cases)["counts"]["offered"], 1)

    def test_stale_lifecycle_and_examples(self):
        self.save()
        item = catalog(self.cases)["items"][0]
        change_lifecycle(self.cases, "a", "pin", reason="保护", expected_revision=item["file_revision"])
        with self.assertRaisesRegex(ValueError, "stale"):
            change_lifecycle(self.cases, "a", "unpin", reason="旧页面", expected_revision=item["file_revision"])
        pc.save_case(self.examples, {"id":"example","title":"灯光例子"})
        receipt = self.recall()
        report = observe_receipt(self.cases, "task-1", receipt)
        self.assertIn("skipped_nonlocal_or_legacy", [v["status"] for v in report["items"]])
        self.assertFalse((self.cases / "example.json").exists())

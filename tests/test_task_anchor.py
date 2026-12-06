import copy
import unittest

from history_core.task_anchor import amend, anchor_view, check_completion, check_step, seal, validate


class TaskAnchorTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"task_id": "actual-job", "goal": "修复图片排版",
                     "source": {"ref": "current-user-message:1", "quote": "修复图片排版，不改入口"},
                     "constraints": ["不改入口"], "allowed_write_scope": ["src/editor", "tests/editor.py"],
                     "criteria": {"layout": "排版不变", "export": "实际导出"}}
        self.packet = seal(self.spec)
        self.step = {"anchor_digest": self.packet["digest"], "goal": self.spec["goal"],
                     "criterion_ids": ["layout"], "action": "读取和修复排版",
                     "write_paths": ["src/editor/render.py", "tests/editor.py"]}

    def test_valid_step_and_exact_quote(self):
        self.assertEqual(check_step(self.packet, self.step)["status"], "declared_step_aligned")
        self.assertEqual(anchor_view(self.packet)["source"], self.spec["source"])

    def test_drift_scope_and_unknown(self):
        result = check_step(self.packet, {**self.step, "goal": "重写首页", "criterion_ids": ["new"],
                                          "write_paths": ["src/editor2/main.py"]})
        self.assertEqual(result["status"], "blocked")
        self.assertIn("goal_changed", result["errors"])
        self.assertIn("unknown_criterion", result["errors"])
        self.assertIn("outside_declared_scope:src/editor2/main.py", result["errors"])

    def test_path_traversal_rejected(self):
        for path in ("src/editor/../main.py", "/src/editor/main.py", "src//editor", "src\\editor", "C:src/editor"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_step(self.packet, {**self.step, "write_paths": [path]})

    def test_tampering_rejected(self):
        packet = copy.deepcopy(self.packet)
        packet["task"]["constraints"].clear()
        with self.assertRaises(ValueError):
            validate(packet)

    def test_correction_retains_original_and_invalidates_old_step(self):
        request = {"previous_digest": self.packet["digest"], "correction": {"ref": "current-user-message:2", "quote": "补充批量导出"},
                   "task": {**self.spec, "goal": "修复图片排版并支持批量导出"}}
        next_packet = amend(self.packet, request)
        self.assertEqual(next_packet["task"]["source"], self.spec["source"])
        self.assertEqual(next_packet["parent_digest"], self.packet["digest"])
        self.assertIn("stale_or_wrong_anchor", check_step(next_packet, self.step)["errors"])
        with self.assertRaises(ValueError):
            amend(self.packet, {**request, "task": {**request["task"], "source": request["correction"]}})

    def test_completion_cannot_hide_open_items(self):
        report = {"anchor_digest": self.packet["digest"], "criteria": {"layout": {"status": "pass", "evidence": ["local-test-log"]}}}
        self.assertEqual(check_completion(self.packet, report)["open_criteria"], ["export"])
        report["criteria"]["export"] = {"status": "pass", "evidence": []}
        self.assertEqual(check_completion(self.packet, report)["status"], "blocked")
        report["criteria"]["export"]["evidence"].append("rendered-png")
        self.assertEqual(check_completion(self.packet, report)["status"], "review_ready")
        self.assertEqual(check_completion(self.packet, {**report, "anchor_digest": "old"})["status"], "blocked")


if __name__ == "__main__":
    unittest.main()

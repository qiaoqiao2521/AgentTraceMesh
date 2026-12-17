import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from audit.handoff import attach_task_anchor, attach_task_continuity
from history_core import asset_checkpoint as assets
from history_core.continuity_state import plan_view, validate_plan
from history_core.task_anchor import anchor_view, seal
from history_core.task_guard import hook, review_packet
from history_core import task_continuity as runtime


class TaskContinuityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home / "project"
        self.root.mkdir()
        (self.root / "src").mkdir()
        (self.root / "checks").mkdir()
        (self.root / "src/shot.bin").write_bytes(b"broken")
        (self.root / "src/face.bin").write_bytes(b"approved-face")
        (self.root / ".gitignore").write_text("src/shot.bin\n")
        (self.root / "checks/check.py").write_text(
            "from pathlib import Path\nimport sys\n"
            "shot=Path('src/shot.bin').read_bytes()\n"
            "face=Path('src/face.bin').read_bytes()\n"
            "assert face == b'approved-face'\n"
            "if sys.argv[1] == 'finish': assert shot == b'fixed'\n"
        )
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.anchor = seal({"task_id": "short-shot", "goal": "Fix the selected shot and preserve its face",
                            "source": {"ref": "fixture-user:1", "quote": "Fix this shot; preserve the approved face."},
                            "constraints": ["Preserve the face"], "allowed_write_scope": ["src"],
                            "criteria": {"contact": "Selected shot is fixed", "preserve": "Face is unchanged"}})
        self.plan = {
            "anchor_digest": self.anchor["digest"],
            "next_action": {"criterion_ids": ["contact"], "action": "Fix only the selected shot",
                            "write_paths": ["src/shot.bin"]},
            "files": ["src/shot.bin", "src/face.bin", "checks/check.py"],
            "protected_files": ["src/face.bin"], "check_files": ["checks/check.py"],
            "environment": {"fixture": "v1"},
            "checks": [
                {"id": phase, "phase": phase, "argv": [sys.executable, "-B", "checks/check.py", phase],
                 "criterion_ids": ["contact", "preserve"], "timeout": 5}
                for phase in ("startup", "finish")
            ],
            "unverified": [
                {"id": "contact-open", "text": "Contact has not been verified",
                 "criterion_ids": ["contact"], "blocking_on": "finish", "check_ids": ["finish"]},
                {"id": "visual-open", "text": "Real Blender visual acceptance is unverified",
                 "criterion_ids": ["contact"], "blocking_on": "none", "check_ids": []},
            ],
        }
        self.pointer = self.home / "active.json"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)

    def start(self, name="baseline"):
        return runtime.start(self.anchor, self.root, self.base, self.plan, self.home / name,
                             execute=True, pointer=self.pointer)

    def report(self, startup):
        current = runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)
        self.assertEqual(current["status"], "startup_current", current)
        report = review_packet(self.anchor, current["observation"])["review_template"]
        for name in report["paths"]:
            report["paths"][name] = {"relation": "direct", "criterion_ids": ["contact"],
                                     "reason": "Fixture reviewer inspected the selected binary change",
                                     "evidence": ["fixture:current-selected-bytes"]}
        for section in ("criteria", "constraints_and_corrections"):
            for key in report[section]:
                report[section][key] = {"status": "pass", "evidence": ["fixture:independent-comparison"]}
        return report

    def finish(self, startup, review=None):
        return runtime.finish(self.anchor, self.root, self.base, self.plan, startup,
                              review if review is not None else self.report(startup), execute=True)

    def test_start_requires_explicit_execution_and_preserves_unknowns(self):
        result = runtime.start(self.anchor, self.root, self.base, self.plan, self.home / "baseline")
        self.assertEqual(result["status"], "blocked")
        self.assertFalse((self.home / "baseline").exists())
        startup = self.start()
        self.assertEqual(startup["status"], "ready_to_work", startup)
        self.assertEqual({row["id"] for row in startup["unresolved"]["items"]}, {"contact-open", "visual-open"})
        self.assertFalse(self.pointer.exists())

    def test_ignored_binary_requires_current_independent_review(self):
        startup = self.start()
        old_review = self.report(startup)
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        current = runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)
        self.assertIn("src/shot.bin", current["observation"]["paths"])
        self.assertNotEqual(old_review["observation_digest"], current["observation"]["observation_digest"])
        self.assertEqual(self.finish(startup, old_review)["status"], "blocked")
        result = self.finish(startup)
        self.assertEqual(result["status"], "checks_passed_review_ready", result)
        self.assertEqual([row["id"] for row in result["unresolved"]["items"]], ["visual-open"])
        self.assertEqual(runtime.verify_finish(self.anchor, self.root, self.base, self.plan, startup, result)["status"], "completion_current")

    def test_failed_completion_cannot_be_promoted_by_review(self):
        startup = self.start()
        result = self.finish(startup)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["checks"]["finish"]["status"], "fail")
        self.assertIn("contact-open", result["unresolved"]["blockers"])
        published = runtime.publish(self.anchor, self.root, self.base, self.plan, startup, result, self.home / "candidate")
        self.assertEqual(published["status"], "blocked")
        self.assertFalse(self.pointer.exists())

    def test_protected_change_blocks_and_baseline_restores_without_overwrite(self):
        startup = self.start()
        (self.root / "src/face.bin").write_bytes(b"damaged")
        current = runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)
        self.assertIn("protected_file_changed:src/face.bin", current["errors"])
        restored = assets.restore_checkpoint(self.home / "baseline", self.home / "restored",
                                             expected_digest=startup["checkpoint"]["manifest_digest"])
        self.assertEqual(restored["status"], "restored")
        self.assertEqual((self.home / "restored/src/face.bin").read_bytes(), b"approved-face")
        self.assertEqual((self.root / "src/face.bin").read_bytes(), b"damaged")

    def test_current_bytes_or_environment_invalidate_old_completion(self):
        startup = self.start()
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        result = self.finish(startup)
        (self.root / "src/shot.bin").write_bytes(b"regressed")
        self.assertIn("stale_completion", runtime.verify_finish(self.anchor, self.root, self.base, self.plan, startup, result)["errors"])
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        self.plan["environment"]["fixture"] = "v2"
        self.assertEqual(runtime.verify_finish(self.anchor, self.root, self.base, self.plan, startup, result)["status"], "blocked")

    def test_changed_checker_and_uncheckpointed_writes_are_rejected(self):
        startup = self.start()
        (self.root / "checks/check.py").write_text("raise SystemExit(0)\n")
        result = runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)
        self.assertIn("checker_or_environment_changed", result["errors"])
        (self.root / "src/extra.py").write_text("uncheckpointed\n")
        result = runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)
        self.assertIn("uncheckpointed_changes", result["errors"])

    def test_completion_check_cannot_modify_its_inputs(self):
        self.plan["checks"][1]["argv"] = [sys.executable, "-c", "from pathlib import Path; Path('src/shot.bin').write_bytes(b'changed by check')"]
        startup = self.start()
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        result = self.finish(startup)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("completion_inputs_changed", result["errors"])

    def test_startup_known_failure_is_not_completion_evidence(self):
        self.plan["checks"][0].update(argv=[sys.executable, "-c", "raise SystemExit(1)"], expected_exit=1)
        self.plan["unverified"].append({"id": "startup-only", "text": "Needs fresh completion evidence",
                                       "criterion_ids": ["contact"], "blocking_on": "finish", "check_ids": ["startup"]})
        startup = self.start()
        self.assertEqual(startup["status"], "ready_to_work")
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        result = self.finish(startup)
        self.assertIn("startup-only", result["unresolved"]["blockers"])
        self.assertEqual(result["status"], "blocked")

    def test_cas_keeps_first_checked_candidate(self):
        first = self.start("first-baseline")
        second = self.start("second-baseline")
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        first_done, second_done = self.finish(first), self.finish(second)
        result = runtime.publish(self.anchor, self.root, self.base, self.plan, first, first_done, self.home / "candidate-one")
        self.assertEqual(result["status"], "candidate_published")
        active = self.pointer.read_bytes()
        with self.assertRaisesRegex(ValueError, "stale publication"):
            runtime.publish(self.anchor, self.root, self.base, self.plan, second, second_done, self.home / "candidate-two")
        self.assertEqual(self.pointer.read_bytes(), active)

    def test_missing_check_results_and_corrupt_snapshot_cannot_resume(self):
        startup = self.start()
        altered = copy.deepcopy(startup)
        altered["checks"] = {}
        altered = runtime._seal({key: value for key, value in altered.items() if key != "receipt_digest"})
        self.assertIn("startup_checks_not_passed", runtime.verify_startup(self.anchor, self.root, self.base, self.plan, altered)["errors"])
        (self.home / "baseline/files/src/shot.bin").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            runtime.verify_startup(self.anchor, self.root, self.base, self.plan, startup)

    def test_unresolved_startup_dependencies_block_work(self):
        self.plan["unverified"].append({"id": "missing", "text": "Necessary assumption has no evidence",
                                       "criterion_ids": ["contact"], "blocking_on": "startup", "check_ids": []})
        result = self.start()
        self.assertEqual(result["status"], "blocked")
        self.assertIn("missing", result["unresolved"]["blockers"])

    @unittest.skipUnless(os.name == "posix", "POSIX process group isolation")
    def test_background_checker_is_rejected_and_stopped(self):
        late = self.home / "late-write"
        program = "import subprocess,sys; subprocess.Popen([sys.executable,'-c',sys.argv[1]])"
        child = "import time; from pathlib import Path; time.sleep(.3); Path(" + repr(str(late)) + ").write_text('bad')"
        check = {"argv": [sys.executable, "-c", program, child], "timeout": 3, "expected_exit": 0}
        result = runtime._run(check, self.root, str(Path(sys.executable).resolve()))
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["reason"], "background_processes")
        time.sleep(.4)
        self.assertFalse(late.exists())

    @unittest.skipUnless(os.name == "posix", "executable script fixture")
    def test_relative_path_executes_the_exact_bound_program(self):
        (self.root / "bin").mkdir()
        executable = self.root / "bin/check-fixture"
        executable.write_text("#!/bin/sh\nexit 7\n")
        executable.chmod(0o700)
        plan = validate_plan(self.anchor, self.plan)
        for check in plan["checks"]:
            check["argv"] = ["check-fixture"]
        with patch.dict(os.environ, {"PATH": "bin"}):
            binding = runtime._binding(plan, self.root)
            path = binding["executables"]["startup"]["path"]
            self.assertEqual(path, str(executable))
            result = runtime._run(plan["checks"][0], self.root, path)
        self.assertEqual(result["returncode"], 7)

    def test_handoff_and_optional_hooks_show_open_work_and_enforce_receipts(self):
        bundle = {"payload": {"goal": "old historical goal"}}
        attach_task_anchor(bundle, anchor_view(self.anchor))
        attach_task_continuity(bundle, plan_view(self.anchor, self.plan))
        self.assertIn("Real Blender", bundle["compact"])
        self.assertLess(bundle["compact"].index("CURRENT CONTINUATION"), bundle["compact"].index("HISTORICAL SESSION"))
        anchor_path, plan_path = self.home / "anchor.json", self.home / "plan.json"
        anchor_path.write_text(json.dumps(self.anchor))
        plan_path.write_text(json.dumps(self.plan))
        env = {"TRACEMESH_TASK_ROOT": str(self.root), "TRACEMESH_TASK_BASE": self.base,
               "TRACEMESH_TASK_CONTRACT": str(anchor_path), "TRACEMESH_TASK_SESSION": "session-a",
               "TRACEMESH_TASK_CONTINUITY_PLAN": str(plan_path)}
        event = {"session_id": "session-a", "cwd": str(self.root), "hook_event_name": "SessionStart", "source": "compact"}
        result = hook(event, host="claude", environ=env)
        self.assertIn("startup_receipt_not_recorded", result["hookSpecificOutput"]["additionalContext"])
        write = {**event, "hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": "src/shot.bin"}}
        self.assertEqual(hook(write, host="claude", environ=env)["hookSpecificOutput"]["permissionDecision"], "deny")
        startup = self.start()
        startup_path = self.home / "startup.json"
        startup_path.write_text(json.dumps(startup))
        env["TRACEMESH_TASK_STARTUP"] = str(startup_path)
        self.assertEqual(hook(write, host="claude", environ=env), {})
        stop = {**event, "hook_event_name": "Stop", "stop_hook_active": False}
        self.assertEqual(hook(stop, host="claude", environ=env)["decision"], "block")
        self.assertNotIn("decision", hook({**stop, "stop_hook_active": True}, host="claude", environ=env))
        (self.root / "src/shot.bin").write_bytes(b"fixed")
        done = self.finish(startup)
        finish_path = self.home / "finish.json"
        finish_path.write_text(json.dumps(done))
        env["TRACEMESH_TASK_FINISH"] = str(finish_path)
        self.assertIn("checks and review are current", hook(stop, host="claude", environ=env)["systemMessage"])

    def test_cli_start_resume_and_checkpoint_entrypoints(self):
        anchor, plan = self.home / "anchor.json", self.home / "plan.json"
        anchor.write_text(json.dumps(self.anchor))
        plan.write_text(json.dumps(self.plan))
        common = ["--contract", str(anchor), "--plan", str(plan), "--root", str(self.root), "--baseline", self.base]
        command = [sys.executable, "-B", "-m", "history_core", "task-guard", "continuity"]
        result = subprocess.run(command + ["start", *common, "--checkpoint", str(self.home / "cli-baseline"), "--execute"],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        startup = self.home / "startup.json"
        startup.write_text(result.stdout)
        result = subprocess.run(command + ["resume", *common, "--startup", str(startup)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "startup_current")
        result = subprocess.run([sys.executable, "-B", "-m", "history_core", "checkpoint", "--help"],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

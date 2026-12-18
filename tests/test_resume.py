"""Synthetic CLI and failure cases. CI never needs real accounts, stores or provider CLIs."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from history_core import resume

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "linux", "Linux CLI")
class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "测试 project"
        self.project.mkdir()
        self.store = self.root / "source"
        self.sid = resume.fixture(self.store, self.project)
        self.source = self.store / "conversations" / (self.sid + ".db")
        self.options = Namespace(
            source="agy-ide:" + self.sid,
            store=self.store,
            to="opencode",
            tail=None,
            new_branch=False,
            prepare=True,
            open=False,
            context=False,
        )

    def cli(self, *flags, cwd=None, status=0):
        result = subprocess.run(
            [sys.executable, "-IB", str(ROOT / "scripts/tm"), "resume", *flags],
            cwd=cwd or self.project,
            env={"HOME": str(self.root), "PATH": "/nonexistent", "LANG": "C.UTF-8"},
            text=True,
            capture_output=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stderr if status else json.loads(result.stdout)

    def test_launcher_preview_and_targets(self):
        before = self.source.read_bytes()
        for target in ("codex", "opencode"):
            result = self.cli(self.options.source, "--store", str(self.store), "--to", target)
            self.assertEqual((result["action"], result["target"]), ("preview", target))
            self.assertEqual(result["project"], str(self.project))
            self.assertNotIn("SYNTH_71", str(result))
        self.assertIn("invalid choice", self.cli("--to", "agy", status=2))
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse((self.root / ".local").exists())

    def test_context_only_preserves_corrections_and_drops_private_fields(self):
        args = (self.options.source, "--store", str(self.store), "--context")
        result = self.cli(*args)
        self.assertEqual(result["authorization"], "context_only")
        rows = result["messages"]
        self.assertEqual([m["role"] for m in rows], ["user", "assistant"] * 2)
        self.assertIn("CORRECTION_72", rows[2]["text"])
        self.assertIn("OPEN_73", rows[3]["text"])
        for hidden in ("PRIVATE_TEST_MARKER", "TOOL_TEST_MARKER", "synthetic-test-not-a-real-key"):
            self.assertNotIn(hidden, str(result))
        self.assertIn("工作区", self.cli(*args, cwd=self.root, status=2))

    def test_summary_cannot_become_authority_or_full_history(self):
        path = self.root / "handoff.json"
        data = {
            "schema_version": "history.handoff.v1",
            "authorization": "context_only",
            "payload": {"session": "example:one", "cwd": str(self.project)},
            "compact": "Test",
        }
        path.write_text(json.dumps(data))
        self.assertEqual(self.cli("handoff:" + str(path))["mode"], "summary_only")
        data["authorization"] = "execute"
        path.write_text(json.dumps(data))
        self.assertIn("handoff", self.cli("handoff:" + str(path), status=2))

    def test_incomplete_source(self):
        with sqlite3.connect(self.source) as db:
            db.execute("UPDATE steps SET step_format=77 WHERE idx=2")
        db.close()
        with self.assertRaisesRegex(ValueError, "未解码"):
            resume.text_rows(self.options, self.project)

    def test_codex_visible_history_paging(self):
        server = resume.Server("codex", self.root, self.root)
        thread = {"thread": {"id": self.sid, "cwd": str(self.project)}}

        def page(items, cursor):
            return {
                "data": [{"id": "turn", "status": "completed", "items": items}],
                "nextCursor": cursor,
            }

        one = page(
            [
                {"type": "userMessage", "content": [{"type": "text", "text": "request"}]},
                {"type": "reasoning", "text": "omit"},
            ],
            "next",
        )
        two = page([{"type": "agentMessage", "text": "answer"}], None)
        with patch.object(server, "call", side_effect=[thread, one, two]) as calls:
            self.assertEqual(
                server.history(self.sid, self.project), [("user", "request"), ("assistant", "answer")]
            )
            self.assertEqual(calls.call_args.args[1]["cursor"], "next")
        with patch.object(server, "call", side_effect=[thread, one, one]):
            with self.assertRaisesRegex(ValueError, "分页"):
                server.history(self.sid, self.project)

    def prepare(self, call):
        with (
            patch("shutil.which", return_value="/synthetic/opencode"),
            patch.object(resume.OpenCode, "call", call),
        ):
            return resume.prepare(self.options, self.project, self.root / "profile", self.root / "state")

    def test_opencode_reuse_verifies_prefix_without_overwriting_new_work(self):
        sessions = {}

        def call(client, action, *args):
            if action == "import":
                data = json.loads(Path(args[-1]).read_text())
                sid = data["info"]["id"]
                self.assertEqual(args[:2], ("--directory", str(self.project)))
                self.assertNotIn("model", data["info"])
                self.assertIn("completed", data["messages"][1]["time"])
                sessions[sid] = data
                return "Imported session: " + sid
            return json.dumps(sessions[args[0]])

        first = self.prepare(call)
        tid = first["target_id"]
        self.assertEqual(first["checked_messages"], 4)
        self.assertEqual(first["argv"], ["opencode", "--standalone", "--session", tid])
        sessions[tid]["messages"].append({"type": "user", "text": "next task"})
        self.assertEqual(self.prepare(call)["action"], "reused")
        self.assertEqual(len(sessions), 1)
        sessions[tid]["messages"][2]["text"] = "wrong scope"
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.prepare(call)
        self.options.new_branch = True
        self.assertNotEqual(self.prepare(call)["target_id"], tid)
        self.assertEqual(sessions[tid]["messages"][-1]["text"], "next task")

    def test_zero_exit_without_import_receipt_is_not_success(self):
        with self.assertRaisesRegex(ValueError, "未确认"):
            self.prepare(lambda *args: "Session already exists")

    def test_reject_empty_or_wrong_native_session(self):
        with patch("shutil.which", return_value="/synthetic/opencode"):
            oc = resume.OpenCode(self.project)
        info = {"id": "ses_a", "location": {"directory": str(self.project)}}
        for sid in ("ses_a", "ses_missing"):
            with patch.object(oc, "call", return_value=json.dumps({"info": info, "messages": []})):
                with self.assertRaises(ValueError):
                    oc.history(sid)
        with self.assertRaises(ValueError):
            resume.native("opencode", "--session")

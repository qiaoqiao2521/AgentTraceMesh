import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


TOOL = Path(__file__).resolve().parents[1] / "tools" / "skill_distill_audit.py"
SPEC = importlib.util.spec_from_file_location("skill_distill_audit", TOOL)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)

GOOD = """---
name: procedure-first
description: "Check the 世界 input."
---
# Procedure-first skill

Entrypoint: `scripts/check.py`

## Procedure

1. Inspect the input fixture.
2. Run the check and confirm the exit status.

   ```bash
   python3 scripts/check.py tests/example.json
   ```

3. Compare the results against the expected output.

```json
{"example": "config only"}
```
"""


def write_skill(root, name, body):
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(body, encoding="utf-8")
    return path


def run_cli(*args, cwd):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], cwd=cwd,
                          capture_output=True, encoding="utf-8")


def test_audit_reports_procedure_first_and_bloated_skills(tmp_path):
    skills = tmp_path / "skills"
    good_path = write_skill(skills, "procedure-first", GOOD)
    long_body = "Context and general narrative without an actionable instruction.\n" * 230
    write_skill(skills, "bloated-prose", long_body)
    json_path, md_path = tmp_path / "audit.json", tmp_path / "audit.md"

    result = run_cli("audit-skills", "--skills-dir", skills, "--out-json", json_path, "--out-md", md_path, cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["summary"] == {
        "skill_count": 2, "bloat_count": 1, "procedure_deficit_count": 1, "missing_anchor_count": 1,
    }
    good, bloated = report["skills"]
    assert good == {
        "skill": "procedure-first", "path": str(good_path), "char_count": len(GOOD), "line_count": len(GOOD.splitlines()),
        "has_frontmatter": True, "description_chars": len("Check the 世界 input."), "has_file_anchor": True,
        "file_anchor_line": 7, "has_ordered_procedure": True, "code_block_count": 1, "has_runnable_commands": True,
        "bloat_flag": False, "procedure_deficit_flag": False, "effectiveness_score": 100, "recommendations": [],
    }
    assert bloated["skill"] == "bloated-prose"
    assert bloated["char_count"] == len(long_body) and bloated["line_count"] == 230
    assert bloated["bloat_flag"] and bloated["procedure_deficit_flag"]
    assert bloated["effectiveness_score"] == 0
    assert any("cbc/mcode" in fix for fix in bloated["recommendations"])
    assert any("numbered Procedure" in fix for fix in bloated["recommendations"])
    markdown = md_path.read_text(encoding="utf-8")
    assert "| procedure-first | 100 |" in markdown
    assert "| bloated-prose | 0 |" in markdown
    assert "2612.12725v1" in markdown


def test_audit_follows_symlink_directories_and_files_and_skips_dangling_links(tmp_path):
    skills = tmp_path / "skills"
    target = write_skill(tmp_path / "external", "real", GOOD)
    skills.mkdir()
    (skills / "directory-link").symlink_to(target.parent, target_is_directory=True)
    (skills / "file-link").mkdir()
    (skills / "file-link" / "SKILL.md").symlink_to(target)
    (skills / "missing-directory").symlink_to(tmp_path / "absent", target_is_directory=True)
    (skills / "missing-file").mkdir()
    (skills / "missing-file" / "SKILL.md").symlink_to(tmp_path / "absent.md")
    (skills / "self-link").symlink_to(skills, target_is_directory=True)
    write_skill(skills / "nested", "beyond-one-level", GOOD)

    report = audit.audit_skills(skills)

    assert [row["skill"] for row in report["skills"]] == ["directory-link", "file-link"]
    assert all(row["effectiveness_score"] == 100 for row in report["skills"])
    assert all(Path(row["path"]).resolve() == target for row in report["skills"])
    assert report["errors"] == []


def test_anchor_scan_stops_at_physical_line_40():
    path = Path("skill/SKILL.md")
    prefix = "See https://example.com/scripts/demo.py and <script-path>.\n" + "Context.\n" * 38
    at_boundary = audit.audit_skill(path, prefix + "Open `scripts/check.py`.\n")
    beyond_boundary = audit.audit_skill(path, prefix + "\nOpen `scripts/check.py`.\n")

    assert at_boundary["file_anchor_line"] == 40
    assert beyond_boundary["file_anchor_line"] is None
    assert not beyond_boundary["has_file_anchor"]


def test_ordered_steps_can_use_inline_commands_and_folded_description():
    skill = audit.audit_skill(Path("inline/SKILL.md"), """---
description: >-
  Verify the repository
  after edits.
---
## Step 1: Run `python3 -m history_core --help`
""")

    assert skill["description_chars"] == len("Verify the repository after edits.")
    assert skill["file_anchor_line"] == 6
    assert skill["has_ordered_procedure"]
    assert skill["code_block_count"] == 0
    assert skill["has_runnable_commands"] and not skill["procedure_deficit_flag"]


@pytest.mark.parametrize(("instruction", "runnable"), [
    ("Inspect `tools/check` and `/repo/config.yaml`.", False),
    ("Inspect `scripts/check.py`.", False),
    ("Run `./scripts/check.sh`.", True),
    ("Run `python3 scripts/check.py`.", True),
])
def test_file_anchors_only_get_command_credit_for_an_invocation(instruction, runnable):
    skill = audit.audit_skill(Path("skill/SKILL.md"), f"1. {instruction}\n2. Check the result.\n")

    assert skill["has_file_anchor"] and skill["has_ordered_procedure"]
    assert skill["has_runnable_commands"] is runnable
    assert skill["procedure_deficit_flag"] is not runnable


def test_examples_config_comments_and_unclosed_fences_do_not_fill_a_procedure():
    path = Path("examples/SKILL.md")
    examples = """# Examples
````markdown
1. List inside an example.
2. Another example item.
```sh
git status
```
````
~~~yaml
run: python3 scripts/build.py
~~~
```sh
# Only a comment
```
"""
    without_commands = audit.audit_skill(path, examples + "```bash\npython3 scripts/build.py\n")
    with_commands = audit.audit_skill(path, examples + "```\n$ python3 scripts/build.py\n```\n")

    assert not without_commands["has_ordered_procedure"]
    assert without_commands["code_block_count"] == 0
    assert not without_commands["has_runnable_commands"]
    assert with_commands["code_block_count"] == 1
    assert with_commands["procedure_deficit_flag"]


@pytest.mark.parametrize(("content", "bloated"), [
    ("x" * 9000, False), ("x" * 9001, True), ("x\n" * 180, False), ("x\n" * 181, True),
])
def test_bloat_limits_are_strict_and_independent(content, bloated):
    assert audit.audit_skill(Path("skill/SKILL.md"), content)["bloat_flag"] is bloated


@pytest.fixture
def markers_json(tmp_path):
    def review(skill, source, session, status, line, time, *, store="worker-store"):
        return {"skill": skill, "source": source, "session_id": session, "store_key": store, "status": status,
                "first_request": {"activity_ts_ms": time, "matched": "private fixture words", "raw_ref": {"line_no": line}},
                "reminder": None, "first_event": None}

    late = review("shot-replication", "mcode", "late-session", "late", 12, 4000)
    late["reminder"] = {"raw_ref": {"record_id": "42"}}
    late["first_event"] = {"event": "skill_file_read", "message_index": 17, "raw_ref": {"json_pointer": "/content/0"}}
    missed = review("blender-mesh-xray", "codebuddy", "missed-session", "expected_unseen", 10, 3000)
    snapshot = {
        "window": {"start": "2026-12-01T00:00:00Z", "end": "2026-12-08T00:00:00Z", "timezone": "Asia/Shanghai"},
        "index_revision": "fixture-revision", "partial": True,
        "summary": {"coverage_unknown_active_sessions": 5},
        "by_source": {
            "codebuddy": {"observable_active_sessions": 8, "sessions_with_event": 2, "rate": 0.25,
                          "coverage_unknown_active_sessions": 2},
            "mcode": {"observable_active_sessions": 0, "sessions_with_event": 0, "rate": None,
                      "coverage_unknown_active_sessions": 3},
            "codex": {"observable_active_sessions": 7, "sessions_with_event": 3, "rate": 3 / 7,
                      "coverage_unknown_active_sessions": 0},
        },
        "stores": [{"source": "mcode", "slot": "worker", "coverage": "legacy_index",
                    "coverage_unknown_active_sessions": 3, "capture_errors": {"private-file": "error"}}],
        "by_event": {"skill_script_requested": 8, "skill_script_receipt": 1},
        "event_coverage": {"skill_script_receipt": {"observable_active_sessions": 7,
                                                    "coverage_unknown_active_sessions": 0, "total_events": 1}},
        "groups": [
            {"source": "codebuddy", "skill": "shot-replication", "event": "skill_script_requested", "total_events": 4},
            {"source": "codex", "skill": "shot-replication", "event": "skill_script_requested", "total_events": 4},
            {"source": "codex", "skill": "shot-replication", "event": "skill_script_receipt", "total_events": 1},
        ],
        "next_offset": 1, "items": [],
        "review_misses": {
            "preset": "studio", "counts": {"expected_unseen": 2, "late": 1, "unknown": 2},
            "confirmed_opportunities": 3, "disputed_opportunities": 1,
            "items": [late, missed, {**missed, "store_key": "second-copy"},
                      review("blender-mesh-xray", "codebuddy", "older-miss", "expected_unseen", 20, 2000),
                      review("disputed-skill", "codex", "fork@recording-a", "expected_unseen", 5, 1000),
                      review("disputed-skill", "codex", "fork@recording-b", "timely", 5, 1000),
                      review("unknown-skill", "mcode", "unknown-session", "unknown", 4, 1000)],
        },
    }
    path = tmp_path / "markers.json"
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    return path


def test_distill_candidates_from_offline_snapshot(markers_json, tmp_path):
    md_path, json_path = tmp_path / "backlog.md", tmp_path / "backlog.json"
    result = run_cli("distill-candidates", "--markers-json", markers_json, "--out-md", md_path, "--out-json", json_path,
                     cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    raw_json = json_path.read_text(encoding="utf-8")
    report = json.loads(raw_json)
    assert report["index_revision"] == "fixture-revision"
    assert report["partial"] is True
    assert report["by_source"]["codebuddy"]["rate"] == 0.25
    assert report["by_source"]["mcode"]["rate"] is None
    coverage = report["coverage_unknown"]
    assert coverage["active_sessions"] == 5 and coverage["by_source"]["mcode"] == 3
    assert coverage["store_gaps"][0]["coverage"] == "legacy_index"
    assert coverage["store_gaps"][0]["capture_error_count"] == 1
    assert report["skill_script_receipt"] == {
        "recorded_requests": 8, "recorded_receipts": 1, "receipt_observable_active_sessions": 7,
        "receipt_coverage_unknown_active_sessions": 0, "codex_recorded_requests": 4, "codex_recorded_receipts": 1,
        "codex_event_count_difference": 3,
    }
    assert report["review_misses"]["disputed_opportunities"] == 1
    assert report["candidate_skill_count"] == 2
    missed, late = report["backlog"]
    assert missed["skill"] == "blender-mesh-xray" and missed["expected_unseen"] == 2
    assert [row["session_id"] for row in missed["trajectories"]] == ["missed-session", "older-miss"]
    assert late["skill"] == "shot-replication" and late["late"] == 1
    assert late["trajectories"][0]["first_event"]["raw_ref"] == {"json_pointer": "/content/0"}
    assert "private fixture words" not in raw_json and "private-file" not in raw_json

    markdown = md_path.read_text(encoding="utf-8")
    assert markdown.index("## Procedure") < markdown.index("## Priority trajectories")
    assert markdown.index("### blender-mesh-xray") < markdown.index("### shot-replication")
    assert "reminder at record 42, first event at message 17" in markdown
    assert "| codebuddy | 2 | 8 | 25.0% | 2 |" in markdown
    assert "| mcode | 0 | 0 | Unknown | 3 |" in markdown
    assert "`skill_script_receipt` events: 1" in markdown
    assert "disputed-skill" not in markdown and "unknown-skill" not in markdown


def test_load_markers_uses_live_command_with_iso_window_and_offline_skips_it(monkeypatch, markers_json):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout='{"by_source": {}}')

    monkeypatch.setattr(audit.subprocess, "run", fake_run)
    assert audit.load_markers(markers_json, None, None)["by_source"]["codebuddy"]["rate"] == 0.25
    assert calls == []
    assert audit.load_markers(None, None, "2026-12-08T12:00:00+08:00") == {"by_source": {}}
    [(command, options)] = calls
    assert command == [sys.executable, "-m", "history_core", "omni", "markers", "--from", "2026-12-01T12:00:00+08:00",
                       "--to", "2026-12-08T12:00:00+08:00", "--sources", "all", "--slots", "all", "--kind", "skill",
                       "--review-misses", "studio"]
    assert options["cwd"] == TOOL.parents[1] and options["check"] and options["capture_output"]


def test_live_failure_suggests_offline_snapshot(monkeypatch, capsys):
    def fail(command, **kwargs):
        raise subprocess.CalledProcessError(1, command, stderr="marker cache unavailable\n")

    monkeypatch.setattr(audit.subprocess, "run", fail)
    with pytest.raises(SystemExit, match="2"):
        audit.main(["distill-candidates", "--to", "2026-12-08"])
    stderr = capsys.readouterr().err
    assert "marker cache unavailable" in stderr and "--markers-json" in stderr


def test_empty_snapshot_keeps_missing_coverage_unknown(tmp_path):
    path = tmp_path / "empty.json"
    path.write_text('{"by_source": {}}', encoding="utf-8")
    result = run_cli("distill-candidates", "--markers-json", path, cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "No undisputed missed or late trajectories" in result.stdout
    assert "Active sessions with unknown coverage: Unknown" in result.stdout
    assert "`skill_script_receipt` events: Unknown" in result.stdout


def test_receipt_gap_preserves_zero_observability_and_skips_overlapping_groups():
    snapshot = {
        "by_source": {"codex": {}, "mcode": {}},
        "by_event": {"skill_script_requested": 8},
        "event_coverage": {"skill_script_receipt": {"observable_active_sessions": 0}},
        "groups": [],
    }
    gap = audit.distill_candidates(snapshot)["skill_script_receipt"]
    assert gap["recorded_requests"] == 8 and gap["recorded_receipts"] == 0
    assert gap["receipt_observable_active_sessions"] == 0
    assert gap["codex_event_count_difference"] is None

    snapshot["event_coverage"]["skill_script_receipt"]["observable_active_sessions"] = 1
    snapshot["groups"] = [{"source": "codex", "event": "skill_script_requested", "slot": "active", "total_events": 3}]
    assert audit.distill_candidates(snapshot)["skill_script_receipt"]["codex_event_count_difference"] is None

"""Synthetic cross-session rule recurrence; never reads real user histories."""
import tempfile
from pathlib import Path

from history_core.problem_cases import save_case
from history_core.rule_feedback import build_rule_feedback


def make_case(identity, *, session, store="store-a", issue="部署后服务仍然启动失败",
              content_hash="b" * 64, revision="a" * 40, partial=False,
              repository="qiaoqiao2521/ops", path=".agents/skills/deploy-check/SKILL.md",
              timestamp=1700000000000):
    request_text = "请检查部署流程"
    request = {
        "id": "m0", "kind": "message", "system": "linux", "source": "codex",
        "store_id": store, "session_id": session, "index_revision": "index-" + session,
        "message_index": 0, "timestamp_ms": timestamp, "text": request_text,
        "char_count": len(request_text), "truncated": False,
        "analysis_window_truncated": False, "text_offset": 0,
    }
    marker_text = "使用 deploy-check"
    marker = {
        "id": "m1", "kind": "message", "system": "linux", "source": "codex",
        "store_id": store, "session_id": session, "index_revision": "index-" + session,
        "message_index": 1, "timestamp_ms": timestamp + 1, "text": marker_text,
        "char_count": len(marker_text), "truncated": False,
        "analysis_window_truncated": False, "text_offset": 0,
        "trace_event_refs": ["t1"],
    }
    rule_identity = {
        "repository": repository, "path": path, "git_revision": revision,
        "content_hash": content_hash, "verification": "unverified_claim",
        "basis": "agent_declared",
    }
    return {
        "id": identity, "title": "部署流程反复失败", "project": "/fixture/ops",
        "question": request_text, "tags": ["自动提炼"], "interpretation": "rule_derived_draft",
        "now": {"judgment": "unknown", "adopted": "unknown", "task_status": "unknown",
                "knowledge_value": "unassessed", "applicability": "unknown", "remaining": []},
        "reuse": {"conditions": "unknown", "steps": [], "avoid": [], "unknowns": ["root cause"]},
        "requirements": [], "evolution": [], "evidence": [request, marker],
        "trace_marker_coverage": {"status": "recorded_markers_only", "observed_in_case": 1,
                                  "absence_is_not_proof": True, "effect_assessment": "not_performed"},
        "trace_events": [{
            "id": "t1", "kind": "skill", "event": "agent_declared", "name": "deploy-check",
            "path": path, "repository": repository, "git_revision": revision,
            "content_hash": content_hash, "association": "same_problem_segment_context",
            "causal_attribution": "not_established", "effect_assessment": "not_performed",
            "rule_identity": rule_identity, "evidence": ["m1"],
        }],
        "signals": [{"kind": "friction_candidate", "basis": "wording", "actor": "user",
                     "text": issue, "text_offset": 0, "text_offset_basis": "indexed_text",
                     "evidence": ["m0"]}],
        "attempts": [{"id": "a0", "tool": "shell", "status": "error",
                      "pairing": "matched_call_id", "call_message_index": 2,
                      "input_excerpt": "deploy", "result_excerpts": ["service failed"],
                      "evidence": ["m2"]}],
        "compression": {"partial": partial, "boundary": {
            "request_anchor": 0, "first_message_index": 0, "last_message_index": 2,
            "starts_mid_problem": False,
        }},
    }


def save(root, case):
    return save_case(root, case)


def test_two_independent_sessions_create_review_only_candidate():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("one", session="session-1"))
        save(root, make_case("two", session="session-2"))
        result = build_rule_feedback(root)
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["status"] == "needs_review"
        assert candidate["independent_incident_count"] == 2
        assert candidate["rule_identity_verification"] == "unverified_claim"
        assert candidate["hypotheses"]["root_cause"] == "unknown"
        assert candidate["promotion"]["patch_application"] is False
        assert candidate["regression"]["status"] == "not_run"


def test_duplicate_recording_copies_do_not_inflate_independent_incidents():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("copy-a", session="same-session", store="slot-a"))
        save(root, make_case("copy-b", session="same-session", store="slot-b"))
        save(root, make_case("independent", session="other-session"))
        result = build_rule_feedback(root)
        assert len(result["candidates"]) == 1
        assert result["candidates"][0]["independent_incident_count"] == 2
        assert result["coverage"]["duplicate_recording_copies_collapsed"] == 1
        copied = next(item for item in result["candidates"][0]["incidents"]
                      if item["session_id"] == "same-session")
        assert len(copied["case_ids"]) == 2


def test_cross_provider_copies_of_same_native_session_do_not_inflate_count():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        codex = make_case("codex-copy", session="shared-session", store="codex-store")
        claude = make_case("claude-copy", session="shared-session", store="claude-store")
        for case in (codex, claude):
            for row in case["evidence"]:
                row["source"] = "codex" if case["id"] == "codex-copy" else "claude"
        save(root, codex)
        save(root, claude)
        save(root, make_case("independent", session="independent-session"))
        result = build_rule_feedback(root)
        assert len(result["candidates"]) == 1
        assert result["candidates"][0]["independent_incident_count"] == 2
        copied = next(item for item in result["candidates"][0]["incidents"]
                      if item["session_id"] == "shared-session")
        assert copied["sources"] == ["claude", "codex"]
        assert copied["duplicate_recording_copies"] == 1


def test_different_rule_versions_do_not_aggregate():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("one", session="session-1", content_hash="b" * 64))
        save(root, make_case("two", session="session-2", content_hash="c" * 64))
        result = build_rule_feedback(root)
        assert result["candidates"] == []
        assert result["coverage"]["groups_below_independent_threshold"] == 2


def test_partial_cases_and_incomplete_rule_identity_are_excluded():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("partial", session="session-1", partial=True))
        save(root, make_case("complete-but-unbound", session="session-2", revision="unknown"))
        result = build_rule_feedback(root)
        assert result["candidates"] == []
        assert result["coverage"]["excluded"]["partial_case"] == 1
        assert result["coverage"]["excluded"]["rule_identity_incomplete"] == 1


def test_conflicting_duplicate_session_anchors_are_excluded_not_counted_twice():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("conflict-a", session="same-session", store="slot-a"))
        save(root, make_case("conflict-b", session="same-session", store="slot-b",
                             issue="另一个完全不同的请求", timestamp=1700000000001))
        save(root, make_case("independent", session="other-session"))
        result = build_rule_feedback(root)
        assert result["candidates"] == []
        assert result["coverage"]["conflicting_recording_groups_excluded"] == 1


def test_dissimilar_failures_are_not_clustered_together():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("one", session="session-1", issue="数据库迁移出现死锁"))
        save(root, make_case("two", session="session-2", issue="网页按钮颜色不正确"))
        result = build_rule_feedback(root)
        assert result["candidates"] == []


def test_corrupt_case_marks_packet_and_candidate_partial():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("one", session="session-1"))
        save(root, make_case("two", session="session-2"))
        (root / "broken.json").write_text("{", encoding="utf-8")
        result = build_rule_feedback(root)
        assert result["partial"] is True
        assert result["candidates"][0]["source_packet_partial"] is True
        assert result["candidates"][0]["source_packet_error_count"] == 1


def test_output_contains_no_causal_or_patch_authority():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        save(root, make_case("one", session="session-1"))
        save(root, make_case("two", session="session-2"))
        result = build_rule_feedback(root)
        candidate = result["candidates"][0]
        assert candidate["hypotheses"]["causal_attribution"] == "not_established"
        assert candidate["promotion"]["status"] == "blocked_pending_review"
        assert candidate["rule_identity"]["verification"] == "unverified_claim"

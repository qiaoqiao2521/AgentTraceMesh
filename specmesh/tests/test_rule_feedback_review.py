"""Synthetic local Git repositories for source-bound rule feedback review."""
import hashlib
import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "review_rule_feedback.py"
SPEC = importlib.util.spec_from_file_location("specmesh_rule_feedback_review", MODULE)
review = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(review)


def run(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def repository(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    run(root, "init", "-q")
    run(root, "config", "user.email", "test@example.invalid")
    run(root, "config", "user.name", "Synthetic Test")
    rule_path = ".agents/skills/deploy-check/SKILL.md"
    rule = root / rule_path
    rule.parent.mkdir(parents=True)
    rule.write_text("# Deploy check\n\nAlways verify the service status.\n", encoding="utf-8")
    (root / ".specmesh" / "memory").mkdir(parents=True)
    (root / ".specmesh" / "memory" / "core.md").write_text(
        "# Core\n\n"
        "- relation: governs | from: `spec://deploy` | "
        "to: `code://.agents/skills/deploy-check/SKILL.md` | "
        "provenance: asserted | scope: area:deploy\n", encoding="utf-8")
    (root / ".specmesh" / "repo-areas.v0.yaml").write_text(
        "areas:\n"
        "  - id: area:deploy\n"
        "    purpose: Deployment rules and verification.\n"
        "    anchors:\n"
        "      - code://.agents/skills/deploy-check/SKILL.md\n"
        "    read_next:\n"
        "      - SPEC.md\n", encoding="utf-8")
    (root / "SPEC.md").write_text("# Deploy\n", encoding="utf-8")
    run(root, "add", ".")
    run(root, "commit", "-qm", "initial")
    run(root, "remote", "add", "origin", "https://github.com/qiaoqiao2521/ops.git")
    revision = run(root, "rev-parse", "HEAD").stdout.strip()
    content = rule.read_bytes()
    candidate = {
        "schema_version": "history.rule-feedback.v1", "authorization": "context_only",
        "candidates": [{
            "id": "rf-test", "status": "needs_review", "source_packet_partial": False,
            "source_packet_error_count": 0, "rule_identity_verification": "unverified_claim",
            "rule_identity": {"repository": "qiaoqiao2521/ops", "path": rule_path,
                              "git_revision": revision, "content_hash": hashlib.sha256(content).hexdigest(),
                              "verification": "unverified_claim", "basis": "agent_declared"},
            "independent_incident_count": 2,
            "incidents": [
                {"case_id": "one", "source": "codex", "store_ids": ["a"], "session_id": "s1",
                 "index_revision": "i1", "request_anchor": 0,
                 "evidence": [{"kind": "message", "message_index": 0, "source": "codex",
                               "store_id": "a", "session_id": "s1", "index_revision": "i1"}]},
                {"case_id": "two", "source": "codex", "store_ids": ["b"], "session_id": "s2",
                 "index_revision": "i2", "request_anchor": 0,
                 "evidence": [{"kind": "message", "message_index": 0, "source": "codex",
                               "store_id": "b", "session_id": "s2", "index_revision": "i2"}]},
            ],
            "hypotheses": {"root_cause": "unknown", "causal_attribution": "not_established"},
            "regression": {"status": "not_run", "target_scenarios": []},
            "promotion": {"status": "blocked_pending_review", "patch_application": False},
        }],
    }
    return root, rule, candidate, content


def test_valid_source_binding_returns_review_only_diff_without_writing(tmp_path):
    root, rule, candidate, original = repository(tmp_path)
    revised = "# Deploy check\n\nVerify service status and capture the result.\n"
    result = review.review_candidate(candidate["candidates"][0], root,
                                     spec_uri="spec://deploy", area="area:deploy",
                                     new_content=revised)
    assert result["status"] == "matched"
    assert result["applied"] is False
    assert result["source_binding"]["identity_verification"] == "historical_and_current_content_verified"
    assert result["proposal"]["applied"] is False
    assert "--- a/" + candidate["candidates"][0]["rule_identity"]["path"] in result["proposal"]["patch"]
    assert rule.read_bytes() == original


def test_wrong_repository_and_unbound_area_fail_closed(tmp_path):
    root, _, candidate, _ = repository(tmp_path)
    wrong = dict(candidate["candidates"][0])
    wrong["rule_identity"] = dict(wrong["rule_identity"], repository="other/project")
    result = review.review_candidate(wrong, root, spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "blocked"
    assert "repository_identity_mismatch" in result["findings"]
    result = review.review_candidate(candidate["candidates"][0], root,
                                     spec_uri="spec://deploy", area="area:missing")
    assert result["status"] == "unbound"
    assert "area_not_current" in result["findings"]


def test_partial_source_packet_is_blocked_before_git_or_map_review(tmp_path):
    root, _, candidate, _ = repository(tmp_path)
    candidate_row = candidate["candidates"][0]
    candidate_row["source_packet_partial"] = True
    candidate_row["source_packet_error_count"] = 1
    result = review.review_candidate(candidate_row, root,
                                     spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "blocked"
    assert "candidate_source_packet_partial" in result["findings"]


def test_missing_asserted_spec_to_rule_edge_is_unbound(tmp_path):
    root, _, candidate, _ = repository(tmp_path)
    (root / ".specmesh" / "memory" / "core.md").write_text("# No asserted edge\n", encoding="utf-8")
    run(root, "add", ".specmesh/memory/core.md")
    run(root, "commit", "-qm", "remove asserted rule relation")
    result = review.review_candidate(candidate["candidates"][0], root,
                                     spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "unbound"
    assert "spec_not_found" in result["findings"]


def test_stale_historical_hash_and_dirty_worktree_are_rejected(tmp_path):
    root, rule, candidate, _ = repository(tmp_path)
    wrong = dict(candidate["candidates"][0])
    wrong["rule_identity"] = dict(wrong["rule_identity"], content_hash="f" * 64)
    result = review.review_candidate(wrong, root, spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "stale"
    assert "historical_content_hash_mismatch" in result["findings"]
    rule.write_text("# Changed in worktree\n", encoding="utf-8")
    result = review.review_candidate(candidate["candidates"][0], root,
                                     spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "stale"
    assert "working_rule_content_changed" in result["findings"]


def test_untracked_and_traversal_rule_paths_fail_closed(tmp_path):
    root, _, candidate, _ = repository(tmp_path)
    untracked = root / "extra" / "SKILL.md"
    untracked.parent.mkdir()
    untracked.write_text("# Untracked\n", encoding="utf-8")
    wrong = dict(candidate["candidates"][0])
    wrong["rule_identity"] = dict(
        wrong["rule_identity"], path="extra/SKILL.md",
        content_hash=hashlib.sha256(untracked.read_bytes()).hexdigest())
    result = review.review_candidate(wrong, root, spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "stale"
    traversal = dict(candidate["candidates"][0])
    traversal["rule_identity"] = dict(traversal["rule_identity"], path="../SKILL.md")
    result = review.review_candidate(traversal, root, spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "blocked"
    assert "rule_identity_invalid" in result["findings"]


def test_symlink_rule_source_is_rejected(tmp_path):
    root, rule, candidate, _ = repository(tmp_path)
    link = root / ".agents" / "skills" / "linked" / "SKILL.md"
    link.parent.mkdir(parents=True)
    link.symlink_to(rule)
    run(root, "add", ".")
    run(root, "commit", "-qm", "add skill symlink")
    revised = dict(candidate["candidates"][0])
    revision = run(root, "rev-parse", "HEAD").stdout.strip()
    revised["rule_identity"] = dict(
        revised["rule_identity"], path=".agents/skills/linked/SKILL.md",
        git_revision=revision)
    result = review.review_candidate(revised, root, spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "blocked"
    assert "rule_source_not_regular_blob" in result["findings"]


def test_staged_rule_change_is_rejected_even_when_worktree_is_readable(tmp_path):
    root, rule, candidate, _ = repository(tmp_path)
    rule.write_text("# Staged change\n", encoding="utf-8")
    run(root, "add", rule.relative_to(root).as_posix())
    result = review.review_candidate(candidate["candidates"][0], root,
                                     spec_uri="spec://deploy", area="area:deploy")
    assert result["status"] == "stale"
    assert "rule_source_index_or_head_mismatch" in result["findings"]


def test_candidate_contract_rejects_duplicate_sessions_and_causal_claims():
    candidate = {
        "status": "needs_review", "source_packet_partial": False,
        "source_packet_error_count": 0, "rule_identity_verification": "unverified_claim",
        "promotion": {"status": "blocked_pending_review", "patch_application": False},
        "hypotheses": {"root_cause": "unknown", "causal_attribution": "not_established"},
        "regression": {"status": "not_run"},
        "independent_incident_count": 2,
        "incidents": [
            {"source": "codex", "session_id": "same", "store_ids": ["x"], "index_revision": "one",
             "request_anchor": 0, "evidence": [{"kind": "message", "message_index": 0,
             "source": "codex", "store_id": "x", "session_id": "same", "index_revision": "one"}]},
            {"source": "codex", "session_id": "same", "store_ids": ["y"], "index_revision": "two",
             "request_anchor": 0, "evidence": [{"kind": "message", "message_index": 0,
             "source": "codex", "store_id": "y", "session_id": "same", "index_revision": "two"}]},
        ],
    }
    try:
        review._candidate_incidents(candidate)
    except ValueError as exc:
        assert str(exc) == "candidate_independent_sessions_invalid"
    else:
        raise AssertionError("duplicate session identities were accepted")

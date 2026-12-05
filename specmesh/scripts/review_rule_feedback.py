#!/usr/bin/env python3
"""Read-only source-bound review of AgentTraceMesh rule-feedback candidates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
for import_root in (REPO_ROOT, SCRIPT_DIR):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))
if __package__:
    from . import map_v0
else:
    import map_v0

from specmesh_port.git_reader import read_git
from specmesh_port.service import SpecMeshService
from specmesh_port.snapshot import DocumentSnapshot, MAX_DOCUMENT_BYTES

SCHEMA = "history.rule-feedback.v1"
OUTPUT_SCHEMA = "specmesh.rule-feedback-review.v1"
MAX_INPUT_BYTES = 1024 * 1024
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}\Z")
_GIT_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z", re.I)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.I)
_AREA = re.compile(r"area:[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_BLOCKED_PARTS = {".git", "generated", "dist", "build", "vendor", "node_modules",
                  ".cache", "__pycache__", ".venv", "venv"}


def load_json(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("candidate_input_too_large")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("candidate_object_required")
    return value


def _literal_rule_path(value):
    if (not isinstance(value, str) or not value or len(value) > 512
            or value.startswith("/") or "\\" in value or ":" in value
            or any(ord(char) < 32 for char in value)):
        return False
    path = PurePosixPath(value)
    return (path.as_posix() == value and all(part not in ("", ".", "..", ".git") for part in path.parts)
            and path.suffix.lower() == ".md"
            and not any(part in _BLOCKED_PARTS for part in path.parts))


def _candidate_incidents(candidate):
    if (candidate.get("source_packet_partial") is not False
            or candidate.get("source_packet_error_count") != 0):
        raise ValueError("candidate_source_packet_partial")
    if candidate.get("status") != "needs_review":
        raise ValueError("candidate_not_reviewable")
    if candidate.get("rule_identity_verification") != "unverified_claim":
        raise ValueError("candidate_identity_state_invalid")
    promotion = candidate.get("promotion")
    if not isinstance(promotion, dict) or promotion.get("patch_application") is not False:
        raise ValueError("candidate_patch_authority_invalid")
    hypotheses = candidate.get("hypotheses")
    if (not isinstance(hypotheses, dict) or hypotheses.get("causal_attribution") != "not_established"
            or hypotheses.get("root_cause") != "unknown"):
        raise ValueError("candidate_causality_contract_invalid")
    regression = candidate.get("regression")
    if not isinstance(regression, dict) or regression.get("status") != "not_run":
        raise ValueError("candidate_regression_state_invalid")
    rows = candidate.get("incidents")
    if not isinstance(rows, list) or not 2 <= len(rows) <= 50:
        raise ValueError("candidate_incident_count_invalid")
    sessions = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("candidate_incident_invalid")
        session = row.get("session_id")
        if not isinstance(session, str) or not session or session in sessions:
            raise ValueError("candidate_independent_sessions_invalid")
        sessions.add(session)
        store_ids = row.get("store_ids")
        if (not isinstance(row.get("source"), str) or not row["source"]
                or not isinstance(row.get("index_revision"), str) or not row["index_revision"]
                or type(row.get("request_anchor")) is not int or row["request_anchor"] < 0
                or not isinstance(store_ids, list) or not store_ids
                or any(not isinstance(value, str) or not value for value in store_ids)
                or not isinstance(row.get("evidence"), list) or not row["evidence"]):
            raise ValueError("candidate_incident_evidence_incomplete")
        request_anchor_seen = False
        for evidence in row["evidence"]:
            if (not isinstance(evidence, dict) or evidence.get("kind") != "message"
                    or type(evidence.get("message_index")) is not int
                    or evidence["message_index"] < 0
                    or evidence.get("source") != row["source"]
                    or evidence.get("session_id") != session
                    or evidence.get("index_revision") != row["index_revision"]
                    or evidence.get("store_id") not in store_ids):
                raise ValueError("candidate_message_locator_invalid")
            if evidence["message_index"] == row["request_anchor"]:
                request_anchor_seen = True
        if not request_anchor_seen:
            raise ValueError("candidate_request_anchor_evidence_missing")
    if candidate.get("independent_incident_count") != len(sessions):
        raise ValueError("candidate_independent_count_mismatch")
    return rows


def _remote_repository(root):
    env = {
        "PATH": os.environ.get("PATH", ""), "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
    }
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=5, env=env, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    remote = result.stdout.strip()
    if remote.startswith("git@github.com:"):
        path = remote.split(":", 1)[1]
    elif remote.startswith("ssh://git@github.com/"):
        path = remote.removeprefix("ssh://git@github.com/")
    else:
        parsed = urlsplit(remote)
        if parsed.hostname != "github.com" or parsed.scheme not in ("https", "http"):
            return None
        path = parsed.path.lstrip("/")
    path = path.removesuffix(".git").strip("/")
    return path if _REPOSITORY.fullmatch(path) else None


def _tree_entry(root, revision, path):
    raw = read_git(root, "ls-tree", "-z", revision, "--", path)
    rows = [row for row in raw.split(b"\0") if row]
    if len(rows) != 1:
        return None
    header, separator, name = rows[0].partition(b"\t")
    fields = header.decode("ascii").split()
    if not separator or len(fields) != 3 or os.fsdecode(name) != path:
        raise ValueError("git_tree_entry_invalid")
    mode, kind, oid = fields
    if kind != "blob" or mode not in ("100644", "100755") or not _GIT_OID.fullmatch(oid):
        raise ValueError("rule_source_not_regular_blob")
    return {"mode": mode, "type": kind, "oid": oid}


def _index_entry(root, path):
    raw = read_git(root, "ls-files", "--stage", "-z", "--", path)
    rows = [row for row in raw.split(b"\0") if row]
    if len(rows) != 1:
        return None
    header, separator, name = rows[0].partition(b"\t")
    fields = header.decode("ascii").split()
    if not separator or len(fields) != 3 or os.fsdecode(name) != path:
        raise ValueError("git_index_entry_invalid")
    mode, oid, stage = fields
    if stage != "0" or mode not in ("100644", "100755") or not _GIT_OID.fullmatch(oid):
        raise ValueError("rule_source_index_not_clean")
    return {"mode": mode, "oid": oid}


def _git_state_unchanged(root, expected_head, path, expected_tree_entry, expected_index_entry):
    current_head = read_git(root, "rev-parse", "HEAD").decode().strip()
    if current_head != expected_head:
        return False
    return (_tree_entry(root, current_head, path) == expected_tree_entry
            and _index_entry(root, path) == expected_index_entry)


def _map_binding(root, spec_uri, area, rule_path):
    if not isinstance(spec_uri, str) or not spec_uri.startswith("spec://") or len(spec_uri) > 256:
        return False, "spec_uri_invalid", None
    if not isinstance(area, str) or not _AREA.fullmatch(area):
        return False, "area_id_invalid", None
    graph = map_v0.build_graph(root)
    nodes = {item["id"]: item for item in graph["nodes"]}
    if spec_uri not in nodes or nodes[spec_uri].get("kind") != "spec":
        return False, "spec_not_found", None
    resolution = graph.get("source_state", {}).get("area_resolution", {})
    area_record = resolution.get(area) if isinstance(resolution, dict) else None
    if not isinstance(area_record, dict) or area_record.get("state") != "current":
        return False, "area_not_current", graph["source_fingerprint"]
    rule_uri = "code://" + rule_path
    rule_node_ids = {rule_uri} | {
        node_id for node_id in nodes if isinstance(node_id, str) and node_id.startswith(rule_uri + "#")
    }
    if not (rule_node_ids & set(nodes)):
        return False, "rule_source_not_in_map", graph["source_fingerprint"]
    anchors = area_record.get("anchors") if isinstance(area_record.get("anchors"), list) else []
    resolved_anchors = {row.get("resolved") for row in anchors if isinstance(row, dict)}
    relations = [
        edge for edge in graph["edges"]
        if edge.get("from") == spec_uri and edge.get("to") in rule_node_ids
        and edge.get("provenance") == "asserted"
        and edge.get("scope") in (None, area)
    ]
    if not relations or not (any(edge.get("scope") == area for edge in relations)
                             or bool(rule_node_ids & resolved_anchors)):
        return False, "rule_not_asserted_for_spec_area", graph["source_fingerprint"]
    return True, None, graph["source_fingerprint"]


def review_candidate(candidate, repo_root, *, spec_uri, area, new_content=None):
    """Return a read-only, source-bound review; never applies candidate text."""
    result = {
        "schema": OUTPUT_SCHEMA, "candidate_id": candidate.get("id") if isinstance(candidate, dict) else None,
        "status": "blocked", "authorization": "review_only",
        "applied": False, "findings": [], "source_binding": None, "proposal": None,
    }

    def fail(status, code):
        result["status"] = status
        result["findings"].append(code)
        return result

    try:
        if not isinstance(candidate, dict) or candidate.get("schema_version", SCHEMA) != SCHEMA:
            return fail("blocked", "candidate_schema_invalid")
        identity = candidate.get("rule_identity")
        if not isinstance(identity, dict):
            return fail("blocked", "rule_identity_missing")
        repository, path = identity.get("repository"), identity.get("path")
        revision, content_hash = identity.get("git_revision"), identity.get("content_hash")
        blob_sha = identity.get("blob_sha")
        if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
                or not _literal_rule_path(path)
                or not isinstance(revision, str) or not _GIT_OID.fullmatch(revision)
                or not isinstance(content_hash, str) or not _SHA256.fullmatch(content_hash)
                or (blob_sha is not None and
                    (not isinstance(blob_sha, str) or not _GIT_OID.fullmatch(blob_sha)))):
            return fail("blocked", "rule_identity_invalid")
        if identity.get("verification") != "unverified_claim" or identity.get("basis") != "agent_declared":
            return fail("blocked", "rule_identity_claim_contract_invalid")
        _candidate_incidents(candidate)

        root_arg = Path(repo_root).resolve(strict=True)
        service = SpecMeshService([root_arg])
        root = service._root(root_arg)
        actual_root = Path(os.fsdecode(read_git(root, "rev-parse", "--show-toplevel")).strip()).resolve()
        if actual_root != root:
            return fail("blocked", "repository_root_mismatch")
        actual_repository = _remote_repository(root)
        if actual_repository is None or actual_repository.casefold() != repository.casefold():
            return fail("blocked", "repository_identity_mismatch")
        head = read_git(root, "rev-parse", "HEAD").decode().strip()
        if not _GIT_OID.fullmatch(head):
            return fail("blocked", "current_head_invalid")

        try:
            observed_revision = read_git(root, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
        except ValueError:
            return fail("stale", "historical_revision_unavailable")
        if observed_revision.lower() != revision.lower():
            return fail("stale", "historical_revision_mismatch")

        historical = _tree_entry(root, revision, path)
        current = _tree_entry(root, head, path)
        index = _index_entry(root, path)
        if historical is None or current is None or index is None:
            return fail("stale", "rule_source_not_tracked_at_both_revisions")
        if current["mode"] != index["mode"] or current["oid"] != index["oid"]:
            return fail("stale", "rule_source_index_or_head_mismatch")
        historical_bytes = read_git(root, "cat-file", "-p", historical["oid"])
        current_bytes = read_git(root, "cat-file", "-p", current["oid"])
        historical_hash = hashlib.sha256(historical_bytes).hexdigest()
        current_hash = hashlib.sha256(current_bytes).hexdigest()
        if historical_hash != content_hash.lower():
            return fail("stale", "historical_content_hash_mismatch")
        if current_hash != content_hash.lower():
            return fail("stale", "current_rule_content_changed")
        if blob_sha is not None and historical["oid"].lower() != blob_sha.lower():
            return fail("stale", "historical_blob_sha_mismatch")

        map_ok, map_reason, map_fingerprint = _map_binding(root, spec_uri, area, path)
        if not map_ok:
            return fail("unbound", map_reason)
        with DocumentSnapshot(root) as snapshot:
            working_bytes = snapshot.read(path)
            observation = snapshot.files[path]
            if (observation is None or observation.git_mode not in ("100644", "100755")
                    or observation.git_mode != current["mode"]):
                return fail("blocked", "rule_source_workspace_not_regular_file")
            snapshot.verify()
        working_hash = hashlib.sha256(working_bytes).hexdigest()
        if working_hash != content_hash.lower():
            return fail("stale", "working_rule_content_changed")

        graph_after = map_v0.build_graph(root)
        if graph_after["source_fingerprint"] != map_fingerprint:
            return fail("stale", "map_sources_changed_during_review")
        if not _git_state_unchanged(root, head, path, current, index):
            return fail("stale", "git_head_or_index_changed_during_review")
        result.update(
            status="matched",
            source_binding={
                "repository": actual_repository, "path": path,
                "historical_revision": revision.lower(), "current_head": head.lower(),
                "historical_content_sha256": historical_hash,
                "current_head_content_sha256": current_hash,
                "working_content_sha256": working_hash,
                "historical_blob_sha": historical["oid"],
                "spec_uri": spec_uri, "area": area, "area_state": "current",
                "map_source_fingerprint": map_fingerprint,
                "identity_verification": "historical_and_current_content_verified",
                "causal_attribution": "not_established",
            },
        )
        if new_content is not None:
            if not isinstance(new_content, str) or len(new_content.encode("utf-8")) > MAX_DOCUMENT_BYTES:
                return fail("blocked", "new_content_invalid")
            proposal = service.propose_update(root, path, base_sha256=content_hash.lower(),
                                               new_content=new_content)
            if proposal.get("applied") is not False or proposal.get("base_sha256") != content_hash.lower():
                return fail("blocked", "proposal_contract_invalid")
            graph_final = map_v0.build_graph(root)
            if graph_final["source_fingerprint"] != map_fingerprint:
                return fail("stale", "map_sources_changed_during_proposal")
            if not _git_state_unchanged(root, head, path, current, index):
                return fail("stale", "git_head_or_index_changed_during_proposal")
            result["proposal"] = {**proposal, "applied": False}
        result["findings"].append("source_and_area_binding_verified; human_review_still_required")
        return result
    except (OSError, ValueError, RuntimeError, UnicodeError, subprocess.SubprocessError) as exc:
        result["status"] = "blocked"
        detail = str(exc)
        result["findings"].append(detail if re.fullmatch(r"[a-z0-9_]+", detail) else type(exc).__name__)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--spec-uri", required=True)
    parser.add_argument("--area", required=True)
    parser.add_argument("--new-content", type=Path, help="Optional human/Agent-authored replacement content; diff only")
    args = parser.parse_args(argv)
    try:
        packet = load_json(args.candidate)
        if (packet.get("schema_version") != SCHEMA or not isinstance(packet.get("candidates"), list)
                or packet.get("partial") is not False):
            raise ValueError("candidate_packet_schema_invalid_or_partial")
        candidate = next((row for row in packet["candidates"]
                          if isinstance(row, dict) and row.get("id") == args.candidate_id), None)
        if candidate is None:
            raise ValueError("candidate_id_not_found")
        new_content = None
        if args.new_content is not None:
            raw = args.new_content.read_bytes()
            if len(raw) > MAX_DOCUMENT_BYTES:
                raise ValueError("new_content_too_large")
            new_content = raw.decode("utf-8")
        result = review_candidate(candidate, args.repo_root, spec_uri=args.spec_uri,
                                  area=args.area, new_content=new_content)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "matched" else 1
    except (OSError, ValueError, UnicodeError, KeyError, TypeError, StopIteration) as exc:
        print(json.dumps({"schema": OUTPUT_SCHEMA, "status": "blocked",
                          "applied": False, "error": type(exc).__name__,
                          "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

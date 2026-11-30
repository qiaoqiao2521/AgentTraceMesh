"""Conservative cross-session recurrence candidates from saved problem cases.

This module reads only the selected local problem-case directory. It never opens
transcripts, scans repositories, calls a model, writes files, or attributes cause.
Rule identities are agent-declared claims until SpecMesh independently verifies
the repository, historical revision, path and content hash.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict

from .evidence import redact_text
from .problem_cases import _case_id, _directory, _paths, _read_case

SCHEMA_VERSION = "history.rule-feedback.v1"
MAX_CASES = 1000
MIN_INCIDENTS = 2
DEFAULT_SIMILARITY = 0.40
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}\Z")
_GIT_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z", re.I)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.I)
_ASCII_TOKEN = re.compile(r"[a-z0-9][a-z0-9_.-]{2,}", re.I)
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_NEGATIVE = re.compile(r"不对|不行|没用|没有用|失败|报错|卡住|未解决|反复|重复|broken|failed|failure|error|stuck|retry", re.I)
_STOP = {"不对", "不行", "没用", "失败", "报错", "问题", "检查", "需要", "应该",
         "还是", "重复", "反复", "error", "failed", "failure", "broken", "stuck", "retry"}


def _relative_path(value):
    if (not isinstance(value, str) or not value or len(value) > 512
            or value == "unknown" or value.startswith("/") or "\\" in value or ":" in value
            or any(ord(char) < 32 for char in value)):
        return False
    return all(part not in ("", ".", "..", ".git") for part in value.split("/"))


def _rule_identity(event):
    identity = event.get("rule_identity")
    if not isinstance(identity, dict):
        return None
    repository = identity.get("repository")
    path = identity.get("path")
    revision = identity.get("git_revision")
    content_hash = identity.get("content_hash")
    if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
            or not _relative_path(path)
            or not isinstance(revision, str) or not _GIT_OID.fullmatch(revision)
            or not isinstance(content_hash, str) or not _SHA256.fullmatch(content_hash)):
        return None
    blob_sha = identity.get("blob_sha")
    if blob_sha is not None and (not isinstance(blob_sha, str) or not _GIT_OID.fullmatch(blob_sha)):
        return None
    return {
        "repository": repository, "path": path,
        "git_revision": revision.lower(), "content_hash": content_hash.lower(),
        "blob_sha": blob_sha.lower() if isinstance(blob_sha, str) else None,
        "verification": "unverified_claim", "basis": "agent_declared",
    }


def _tokens(text):
    value = str(text or "").casefold()
    tokens = set(_ASCII_TOKEN.findall(value))
    for run in _CJK_RUN.findall(value):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[index:index + 2] for index in range(len(run) - 1))
    return {token for token in tokens if token not in _STOP and len(token) > 1}


def _similarity(left, right):
    if left["failure_tools"] and right["failure_tools"] and not (
            left["failure_tools"] & right["failure_tools"]):
        return 0.0
    a, b = left["issue_tokens"], right["issue_tokens"]
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _case_issue(case):
    signals = case.get("signals") if isinstance(case.get("signals"), list) else []
    selected = []
    for signal in signals:
        if not isinstance(signal, dict):
            continue
        kind, text = signal.get("kind"), signal.get("text")
        if kind in ("friction_candidate", "tool_error") and isinstance(text, str):
            selected.append({"kind": kind, "text": redact_text(text)[:360]})
        elif (kind == "user_correction_or_continuation_candidate" and isinstance(text, str)
              and _NEGATIVE.search(text)):
            selected.append({"kind": kind, "text": redact_text(text)[:360]})
    attempts = case.get("attempts") if isinstance(case.get("attempts"), list) else []
    failed = []
    for attempt in attempts:
        if not isinstance(attempt, dict) or attempt.get("status") != "error":
            continue
        tool = attempt.get("tool")
        if isinstance(tool, str) and tool:
            failed.append(tool[:80].casefold())
        excerpts = attempt.get("result_excerpts")
        excerpts = excerpts if isinstance(excerpts, list) else []
        for excerpt in (attempt.get("input_excerpt"), *excerpts):
            if isinstance(excerpt, str) and excerpt:
                selected.append({"kind": "failed_tool_excerpt", "text": redact_text(excerpt)[:360]})
    if not selected:
        return None
    tokens = _tokens(" ".join(item["text"] for item in selected))
    if not tokens:
        return None
    return {"signals": selected[:8], "failure_tools": set(failed), "issue_tokens": tokens}


def _request_evidence(case):
    compression = case.get("compression")
    compression = compression if isinstance(compression, dict) else {}
    boundary = compression.get("boundary")
    boundary = boundary if isinstance(boundary, dict) else {}
    anchor = boundary.get("request_anchor")
    if type(anchor) is not int or anchor < 0:
        return None, "request_anchor_unknown"
    evidence = case.get("evidence") if isinstance(case.get("evidence"), list) else []
    row = next((item for item in evidence if isinstance(item, dict)
                and item.get("kind") == "message" and item.get("message_index") == anchor), None)
    if row is None:
        return None, "request_evidence_missing"
    text = row.get("text")
    char_count = row.get("char_count")
    if (not isinstance(text, str) or type(char_count) is not int
            or len(text) != char_count or row.get("truncated") is True
            or row.get("analysis_window_truncated") is True):
        return None, "request_identity_incomplete"
    required = ("source", "store_id", "session_id", "index_revision")
    if any(not isinstance(row.get(key), str) or not row[key] for key in required):
        return None, "request_source_identity_incomplete"
    stamp = row.get("timestamp_ms")
    if type(stamp) is not int or stamp < 0:
        return None, "request_timestamp_unknown"
    import hashlib
    return {
        "source": row["source"], "store_id": row["store_id"], "session_id": row["session_id"],
        "index_revision": row["index_revision"], "message_index": anchor,
        "timestamp_ms": stamp, "request_sha256": hashlib.sha256(text.encode()).hexdigest(),
    }, None


def _incident(case, path):
    compression = case.get("compression")
    compression = compression if isinstance(compression, dict) else {}
    if compression.get("partial") is True:
        return None, "partial_case"
    coverage = case.get("trace_marker_coverage")
    if not isinstance(coverage, dict) or coverage.get("status") != "recorded_markers_only":
        return None, "trace_coverage_unavailable"
    request, reason = _request_evidence(case)
    if reason:
        return None, reason
    issue = _case_issue(case)
    if issue is None:
        return None, "no_observed_friction"
    events = case.get("trace_events") if isinstance(case.get("trace_events"), list) else []
    rules = {}
    for event in events:
        if not isinstance(event, dict) or event.get("kind") != "skill":
            continue
        identity = _rule_identity(event)
        if identity is None:
            continue
        key = (identity["repository"], identity["path"], identity["git_revision"], identity["content_hash"])
        rules.setdefault(key, {"identity": identity, "event_ids": [], "associations": set()})
        event_id = event.get("id")
        if isinstance(event_id, str):
            rules[key]["event_ids"].append(event_id)
        association = event.get("association")
        if isinstance(association, str):
            rules[key]["associations"].add(association)
    if not rules:
        return None, "rule_identity_incomplete"
    return {
        "case_id": case["id"], "case_path": path.name,
        "source": request["source"], "store_id": request["store_id"],
        "session_id": request["session_id"], "index_revision": request["index_revision"],
        "request_anchor": request["message_index"], "request_timestamp_ms": request["timestamp_ms"],
        "request_sha256": request["request_sha256"], "project": case.get("project", "unknown"),
        "rules": rules, "issue": issue,
        "evidence": [
            {"kind": "message", "id": item.get("id"), "message_index": item.get("message_index"),
             "text_offset": item.get("text_offset", 0), "source": item.get("source"),
             "store_id": item.get("store_id"), "session_id": item.get("session_id"),
             "index_revision": item.get("index_revision")}
            for item in case.get("evidence", []) if isinstance(item, dict)
            and item.get("kind") == "message"
        ],
        "attempts": [
            {"id": item.get("id"), "tool": item.get("tool"), "status": item.get("status"),
             "pairing": item.get("pairing"), "call_message_index": item.get("call_message_index"),
             "result_message_indexes": item.get("result_message_indexes", []),
             "evidence": item.get("evidence", [])}
            for item in case.get("attempts", []) if isinstance(item, dict)
        ],
        "signals": issue["signals"],
    }, None


def _deduplicate_incidents(rows):
    """Collapse exact recording copies; conflicting same-session anchors are excluded."""
    by_base = defaultdict(list)
    for row in rows:
        # Session IDs and request anchors are provider-native; source/store copies
        # of the same native recording must not inflate the independent count.
        base = (row["session_id"], row["request_anchor"])
        by_base[base].append(row)
    unique, excluded, copies = [], [], 0
    for _, group in sorted(by_base.items()):
        fingerprints = {(item["request_timestamp_ms"], item["request_sha256"]) for item in group}
        if len(fingerprints) != 1:
            excluded.extend((item, "conflicting_recording_identity") for item in group)
            continue
        first = sorted(group, key=lambda item: (item["store_id"], item["case_id"]))[0]
        merged = dict(first)
        merged["case_ids"] = sorted({item["case_id"] for item in group})
        merged["store_ids"] = sorted({item["store_id"] for item in group})
        merged["sources"] = sorted({item["source"] for item in group})
        merged["duplicate_recording_copies"] = max(0, len(group) - 1)
        copies += merged["duplicate_recording_copies"]
        merged["rules"] = {}
        for item in group:
            for key, value in item["rules"].items():
                target = merged["rules"].setdefault(key, {
                    "identity": value["identity"], "event_ids": [], "associations": set()})
                target["event_ids"].extend(value["event_ids"])
                target["associations"].update(value["associations"])
        unique.append(merged)
    return unique, excluded, copies


def _clusters(incidents, threshold):
    clusters = []
    for incident in sorted(incidents, key=lambda item: (item["session_id"], item["case_id"])):
        matches = []
        for cluster in clusters:
            scores = [_similarity(incident["issue"], member["issue"]) for member in cluster]
            if scores and all(score >= threshold for score in scores):
                matches.append(cluster)
        if len(matches) == 1:
            matches[0].append(incident)
        else:
            clusters.append([incident])
    return clusters


def build_rule_feedback(directory=None, *, min_incidents=MIN_INCIDENTS,
                        min_similarity=DEFAULT_SIMILARITY, max_cases=MAX_CASES):
    if type(min_incidents) is not int or not MIN_INCIDENTS <= min_incidents <= 10:
        raise ValueError("invalid_feedback_min_incidents")
    if (type(min_similarity) not in (int, float) or isinstance(min_similarity, bool)
            or not 0.25 <= min_similarity <= 1.0):
        raise ValueError("invalid_feedback_similarity")
    if type(max_cases) is not int or not 1 <= max_cases <= MAX_CASES:
        raise ValueError("invalid_feedback_max_cases")
    root = _directory(directory)
    paths = _paths(root)
    if len(paths) > max_cases:
        raise ValueError("feedback_case_limit_exceeded")
    errors, excluded_counts, rows = [], Counter(), []
    for path in paths:
        try:
            identity = _case_id(path.stem)
            case, warnings = _read_case(path, identity)
            if warnings:
                excluded_counts["case_warnings"] += 1
                continue
            row, reason = _incident(case, path)
            if reason:
                excluded_counts[reason] += 1
                continue
            rows.append(row)
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            errors.append({"case_id": path.stem, "error": type(exc).__name__,
                           "detail": redact_text(str(exc))[:240]})
    incidents, conflicts, duplicate_copies = _deduplicate_incidents(rows)
    for _, reason in conflicts:
        excluded_counts[reason] += 1
    by_rule = defaultdict(list)
    for incident in incidents:
        for key, rule in incident["rules"].items():
            item = dict(incident)
            item["rule"] = rule
            by_rule[key].append(item)
    candidates, below_threshold = [], 0
    for rule_key, rule_incidents in sorted(by_rule.items()):
        for cluster in _clusters(rule_incidents, float(min_similarity)):
            session_ids = sorted({item["session_id"] for item in cluster})
            if len(session_ids) < min_incidents:
                below_threshold += 1
                continue
            identity = cluster[0]["rule"]["identity"]
            incident_refs = []
            for item in sorted(cluster, key=lambda value: (value["session_id"], value["case_id"])):
                incident_id = hashlib.sha256(json.dumps(
                    [item["source"], item["session_id"], item["request_anchor"],
                     item["request_timestamp_ms"], item["request_sha256"]],
                    separators=(",", ":")).encode()).hexdigest()[:24]
                incident_refs.append({
                    "incident_id": incident_id, "case_id": item["case_id"],
                    "case_ids": item["case_ids"], "source": item["source"],
                    "sources": item["sources"], "store_ids": item["store_ids"],
                    "session_id": item["session_id"],
                    "index_revision": item["index_revision"], "project": item["project"],
                    "request_anchor": item["request_anchor"],
                    "request_timestamp_ms": item["request_timestamp_ms"],
                    "trace_event_ids": sorted(set(item["rule"]["event_ids"])),
                    "associations": sorted(item["rule"]["associations"]),
                    "failure_tools": sorted(item["issue"]["failure_tools"]),
                    "signals": item["signals"], "evidence": item["evidence"],
                    "attempts": item["attempts"],
                    "duplicate_recording_copies": item["duplicate_recording_copies"],
                })
            material = {"rule": rule_key, "incidents": sorted(item["incident_id"] for item in incident_refs)}
            candidate_id = "rf-" + hashlib.sha256(json.dumps(
                material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]
            scores = [_similarity(cluster[i]["issue"], cluster[j]["issue"])
                      for i in range(len(cluster)) for j in range(i + 1, len(cluster))]
            candidates.append({
                "id": candidate_id, "status": "needs_review",
                "source_packet_partial": bool(errors),
                "source_packet_error_count": len(errors),
                "reason": "同一条 Agent 声明的规则身份在多个独立 session 中与相似受阻/失败信号共现；尚未核验历史来源，也未建立因果。",
                "rule_identity": identity, "rule_identity_verification": "unverified_claim",
                "independent_incident_count": len(session_ids),
                "similarity": {"method": "complete_link_mixed_ascii_and_cjk_bigram_jaccard",
                               "threshold": float(min_similarity),
                               "minimum_pair_score": min(scores) if scores else 1.0,
                               "semantic_judgment": "not_performed"},
                "incidents": incident_refs,
                "observed_facts": [
                    "各 incident 的 session_id 不同；同一 session 的跨 store/provider 副本已合并。",
                    "相同 session 的重复录制副本已合并，不计为独立 incident。",
                    "规则身份来自 Agent 声明，必须由 SpecMesh 对仓库、revision、路径和内容哈希重新核验。",
                    "规则事件与摩擦信号共现不证明规则导致失败。",
                ],
                "hypotheses": {"root_cause": "unknown", "causal_attribution": "not_established"},
                "regression": {"status": "not_run", "target_scenarios": []},
                "promotion": {"status": "blocked_pending_review", "patch_application": False},
            })
    candidates.sort(key=lambda item: (item["rule_identity"]["repository"],
                                      item["rule_identity"]["path"], item["id"]))
    conflict_groups = len({(item["session_id"], item["request_anchor"])
                           for item, _ in conflicts})
    return {
        "schema_version": SCHEMA_VERSION, "authorization": "context_only",
        "scope": "selected_local_problem_case_directory",
        "current_verification": "not_performed",
        "status": "partial" if errors else "complete_for_selected_case_directory",
        "partial": bool(errors),
        "coverage": {
            "case_files_seen": len(paths), "eligible_case_rows": len(rows),
            "deduplicated_incidents": len(incidents),
            "duplicate_recording_copies_collapsed": duplicate_copies,
            "conflicting_recording_groups_excluded": conflict_groups,
            "rule_identity_groups": len(by_rule), "candidates": len(candidates),
            "groups_below_independent_threshold": below_threshold,
            "excluded": dict(sorted(excluded_counts.items())), "errors": errors,
        },
        "parameters": {"min_incidents": min_incidents, "min_similarity": float(min_similarity),
                       "max_cases": max_cases},
        "candidates": candidates,
        "limits": [
            "只读取指定本地案例目录，不扫描原始 transcript、其它 store 或项目仓库。",
            "没有完整 repository/path/git_revision/content_hash 时不聚合同一规则版本。",
            "同一 session 的重复录制不会增加独立 incident；冲突副本会整体排除。",
            "版本身份仍是 Agent 声明，必须由 SpecMesh 核验；本工具不判断根因或修改规则。",
        ],
    }

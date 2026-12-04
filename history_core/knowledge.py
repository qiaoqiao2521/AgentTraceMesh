"""Lifecycle and opt-in reuse accounting for the existing problem-case catalog.

No new database, model, transcript scan, or implicit telemetry. A tracked
candidate is an offer, not proof of use. Decisions and outcomes are reported
by the caller with evidence references; TraceMesh does not verify causality.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import sys

from .evidence import redact_text

FIELD = "knowledge_lifecycle"
SCHEMA = "history.knowledge-lifecycle.v1"
STATES = {"active", "archived", "superseded"}
MAX_EVENTS = 128
MAX_OPPORTUNITIES = 256
MAX_CASES = 1000
MAX_BYTES = 32 * 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}\Z")
STAGES = {"reviewed", "applied", "rejected", "validated", "failed"}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def revision(case):
    """Digest normalized public case content, not mutable lifecycle counters."""
    return _hash({k: v for k, v in case.items() if k != FIELD})


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("knowledge_timestamp_invalid")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("knowledge_timestamp_invalid")
    return value


def _text(value, maximum=300):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("knowledge_text_invalid")
    return redact_text(value.strip())


def _digest(value):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise ValueError("knowledge_revision_invalid")
    return value


def _task_key(task_id):
    # Opaque caller-chosen task identity, not a transcript or task description.
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", task_id):
        raise ValueError("knowledge_task_id_invalid")
    return _hash(["task", task_id])


def new_metadata(*, created=False, now=None):
    now = now or _now()
    return {"schema_version": SCHEMA, "status": "active", "pinned": False,
            "created_at": now if created else None, "managed_at": now,
            "touched_at": now, "superseded_by": None, "transitions": [], "opportunities": []}


def metadata(case):
    """Validate managed metadata, treating legacy cases as active without inventing dates."""
    if FIELD not in case:
        return {"schema_version": SCHEMA, "status": "active", "pinned": False,
                "created_at": None, "managed_at": None, "touched_at": None,
                "superseded_by": None, "transitions": [], "opportunities": []}
    value = case[FIELD]
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA:
        raise ValueError("knowledge_metadata_invalid")
    if set(value) != set(new_metadata(now="unused")):
        raise ValueError("knowledge_metadata_fields_invalid")
    if value["status"] not in STATES or type(value["pinned"]) is not bool:
        raise ValueError("knowledge_state_invalid")
    if value["pinned"] and value["status"] != "active":
        raise ValueError("knowledge_inactive_pinned")
    from .problem_cases import _case_id
    if value["status"] == "superseded":
        if _case_id(value["superseded_by"]) == case["id"]:
            raise ValueError("knowledge_self_supersession")
    elif value["superseded_by"] is not None:
        raise ValueError("knowledge_successor_invalid")
    for field in ("created_at", "managed_at", "touched_at"):
        if value[field] is not None:
            _timestamp(value[field])
    if value["managed_at"] is None or value["touched_at"] is None:
        raise ValueError("knowledge_managed_timestamp_required")
    transitions = value["transitions"]
    if not isinstance(transitions, list) or len(transitions) > MAX_EVENTS:
        raise ValueError("knowledge_transition_limit")
    for item in transitions:
        if not isinstance(item, dict) or set(item) != {"action", "at", "reason", "revision", "successor"}:
            raise ValueError("knowledge_transition_invalid")
        if item["action"] not in ("pin", "unpin", "archive", "restore", "supersede"):
            raise ValueError("knowledge_transition_invalid")
        _timestamp(item["at"])
        _text(item["reason"])
        _digest(item["revision"])
        if item["action"] == "supersede":
            _case_id(item["successor"])
        elif item["successor"] is not None:
            raise ValueError("knowledge_transition_invalid")
    opportunities = value["opportunities"]
    if not isinstance(opportunities, list) or len(opportunities) > MAX_OPPORTUNITIES:
        raise ValueError("knowledge_opportunity_limit")
    seen = set()
    for item in opportunities:
        if not isinstance(item, dict) or set(item) != {"task_key", "revision", "offered_at", "stages"}:
            raise ValueError("knowledge_opportunity_invalid")
        key = (_digest(item["task_key"]), _digest(item["revision"]))
        if key in seen:
            raise ValueError("knowledge_duplicate_opportunity")
        seen.add(key)
        _timestamp(item["offered_at"])
        stages = item["stages"]
        if not isinstance(stages, list) or len(stages) > 3:
            raise ValueError("knowledge_stages_invalid")
        previous = []
        for event in stages:
            if not isinstance(event, dict) or set(event) != {"stage", "at", "evidence"}:
                raise ValueError("knowledge_stage_invalid")
            _allow_stage(previous, event["stage"])
            _timestamp(event["at"])
            _text(event["evidence"])
            previous.append(event["stage"])
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _allow_stage(previous, stage):
    if not previous:
        allowed = {"reviewed"}
    elif previous == ["reviewed"]:
        allowed = {"applied", "rejected"}
    elif previous == ["reviewed", "applied"]:
        allowed = {"validated", "failed"}
    else:
        allowed = set()
    if stage not in allowed:
        raise ValueError("knowledge_stage_transition_invalid")


def prepare_save(case, previous, *, managed_update=False):
    """Preserve reserved fields on ordinary saves and generated updates.

    This does not perform I/O; the caller retains the existing revision check.
    """
    incoming = dict(case)
    if managed_update:
        metadata(incoming)
        return incoming
    incoming.pop(FIELD, None)
    if previous is None:
        incoming[FIELD] = new_metadata(created=True)
        return incoming
    old = metadata(previous)
    changed = revision(previous) != revision(incoming)
    if changed and old["status"] != "active":
        raise ValueError("knowledge_inactive_restore_first")
    if FIELD not in previous:
        # Actual creation time of existing pre-lifecycle cases is unknown.
        old = new_metadata()
    elif changed:
        old["touched_at"] = _now()
    incoming[FIELD] = old
    return incoming


def _load(directory, case_id):
    from .problem_cases import _directory, _case_id, _read_case_raw, _normalize, _MAX_CASE_BYTES
    root = _directory(directory)
    identity = _case_id(case_id)
    try:
        raw, file_revision = _read_case_raw(root / (identity + ".json"), identity, max_bytes=_MAX_CASE_BYTES)
    except FileNotFoundError:
        raise ValueError("knowledge_local_case_not_found") from None
    case, _ = _normalize(raw, identity)
    meta = metadata(case)
    if FIELD not in case:
        meta = new_metadata()
    return root, case, file_revision, meta


def _commit(root, case, file_revision, meta):
    from .problem_cases import save_case
    case[FIELD] = meta
    result = save_case(root, case, _expected_revision=file_revision, _knowledge_update=True)
    return {"case_id": case["id"], "revision": revision(result["case"]),
            "status": meta["status"], "pinned": meta["pinned"]}


def change_lifecycle(directory, case_id, action, *, reason, successor=None, expected_revision=None):
    root, case, file_revision, meta = _load(directory, case_id)
    if expected_revision is not None and _digest(expected_revision) != file_revision[-1]:
        raise ValueError("knowledge_stale_revision")
    reason = _text(reason)
    if action not in ("pin", "unpin", "archive", "restore", "supersede"):
        raise ValueError("knowledge_action_invalid")
    if action != "supersede" and successor is not None:
        raise ValueError("knowledge_unexpected_successor")
    state = meta["status"]
    if action in ("pin", "unpin"):
        if state != "active":
            raise ValueError("knowledge_inactive_case")
        target = action == "pin"
        if meta["pinned"] == target:
            return {"case_id": case_id, "status": state, "pinned": target, "changed": False}
        meta["pinned"] = target
    elif action == "restore":
        if state == "active":
            return {"case_id": case_id, "status": state, "pinned": meta["pinned"], "changed": False}
        meta.update(status="active", pinned=False, superseded_by=None)
    else:
        if state != "active" or meta["pinned"]:
            raise ValueError("knowledge_unpin_or_restore_first")
        if action == "supersede":
            if successor == case_id:
                raise ValueError("knowledge_self_supersession")
            _, _, _, next_meta = _load(directory, successor)
            if next_meta["status"] != "active":
                raise ValueError("knowledge_successor_not_active")
        meta.update(status="archived" if action == "archive" else "superseded",
                    pinned=False, superseded_by=successor)
    if len(meta["transitions"]) >= MAX_EVENTS:
        raise ValueError("knowledge_transition_limit")
    now = _now()
    meta["touched_at"] = now
    meta["transitions"].append({"action": action, "at": now, "reason": reason,
                                 "revision": revision(case), "successor": successor})
    return {**_commit(root, case, file_revision, meta), "changed": True}


def _opportunity(meta, task_key, content_revision):
    return next((v for v in meta["opportunities"]
                 if v["task_key"] == task_key and v["revision"] == content_revision), None)


def _offer(directory, task_key, case_id, content_revision):
    root, case, file_revision, meta = _load(directory, case_id)
    if _opportunity(meta, task_key, content_revision) is not None:
        return "unchanged"
    if meta["status"] != "active" or revision(case) != content_revision:
        raise ValueError("knowledge_stale_or_inactive_case")
    if len(meta["opportunities"]) >= MAX_OPPORTUNITIES:
        raise ValueError("knowledge_opportunity_limit")
    meta["opportunities"].append({"task_key": task_key, "revision": content_revision,
                                  "offered_at": _now(), "stages": []})
    _commit(root, case, file_revision, meta)
    return "offered"


def observe_receipt(directory, task_id, receipt):
    """Opt-in record of candidates delivered to a caller; replay is idempotent."""
    task_key = _task_key(task_id)
    if not isinstance(receipt, dict):
        raise ValueError("knowledge_receipt_invalid")
    version = receipt.get("schema_version")
    if version == "history.case-recall.v1":
        candidates = receipt.get("items")
        if not isinstance(candidates, list) or len(candidates) > 20:
            raise ValueError("knowledge_receipt_candidates_invalid")
        candidates = [item for item in candidates if isinstance(item, dict)]
        candidates = [(item, item.get("origin")) for item in candidates]
    elif version == "history.context-gap.v1":
        gaps = receipt.get("gaps")
        if not isinstance(gaps, list) or len(gaps) > 8:
            raise ValueError("knowledge_receipt_gaps_invalid")
        candidates = []
        for gap in gaps:
            if not isinstance(gap, dict) or not isinstance(gap.get("candidates"), list) or len(gap["candidates"]) > 3:
                raise ValueError("knowledge_receipt_candidates_invalid")
            candidates.extend((item, item.get("case_origin")) for item in gap["candidates"]
                              if isinstance(item, dict) and item.get("origin") == "case")
    else:
        raise ValueError("knowledge_receipt_version_invalid")
    from .problem_cases import _case_id
    results, seen = [], set()
    for candidate, origin in candidates:
        identity = candidate.get("id")
        try:
            identity = _case_id(identity)
            if origin != "local":
                results.append({"case_id": identity, "status": "skipped_nonlocal_or_legacy"})
                continue
            digest = _digest(candidate.get("case_revision"))
            if (identity, digest) in seen:
                continue
            seen.add((identity, digest))
            status = _offer(directory, task_key, identity, digest)
            results.append({"case_id": identity, "revision": digest, "status": status})
        except (ValueError, OSError, TypeError, RecursionError) as exc:
            results.append({"case_id": redact_text(str(identity))[:128], "status": "error",
                            "error": redact_text(str(exc))[:300]})
    return {"schema_version": "history.knowledge-observation.v1", "items": results,
            "partial": bool(receipt.get("partial") or any(i["status"] == "error" or i["status"].startswith("skipped") for i in results)),
            "basis": "caller_reported_receipt_not_authenticated",
            "current_verification": "not_performed"}


def record_stage(directory, task_id, case_id, content_revision, stage, *, evidence):
    task_key, content_revision = _task_key(task_id), _digest(content_revision)
    evidence = _text(evidence)
    if stage not in STAGES:
        raise ValueError("knowledge_stage_invalid")
    root, case, file_revision, meta = _load(directory, case_id)
    item = _opportunity(meta, task_key, content_revision)
    if item is None:
        raise ValueError("knowledge_offer_required")
    previous = [e["stage"] for e in item["stages"]]
    if stage in previous:
        same = next(e for e in item["stages"] if e["stage"] == stage)
        if same["evidence"] != evidence:
            raise ValueError("knowledge_conflicting_stage")
        return {"case_id": case_id, "revision": content_revision, "stage": stage, "changed": False}
    _allow_stage(previous, stage)
    if stage in ("reviewed", "applied") and (meta["status"] != "active" or revision(case) != content_revision):
        raise ValueError("knowledge_stale_or_inactive_case")
    now = _now()
    item["stages"].append({"stage": stage, "at": now, "evidence": evidence})
    if stage == "applied":
        meta["touched_at"] = now
    _commit(root, case, file_revision, meta)
    return {"case_id": case_id, "revision": content_revision, "stage": stage, "changed": True,
            "basis": "caller_reported_with_reference", "current_verification": "not_performed"}


def _counts(opportunities):
    counts = dict(offered=len(opportunities), reviewed=0, applied=0, rejected=0, validated=0, failed=0)
    for entry in opportunities:
        for event in entry["stages"]:
            counts[event["stage"]] += 1
    return counts


def _rate(n, d):
    return round(n / d, 6) if d else None


def catalog(directory=None, *, project=None):
    """Read local cases only; never scan the original history or example corpus."""
    from .problem_cases import _directory, _paths, _case_id, _read_case_raw, _normalize, _MAX_CASE_BYTES
    root = _directory(directory)
    paths = _paths(root)
    errors, items, all_ops = [], [], []
    remaining = MAX_BYTES
    status_counts = dict(active=0, archived=0, superseded=0, pinned=0)
    limited = len(paths) > MAX_CASES
    for path in paths[:MAX_CASES]:
        if remaining <= 0:
            limited = True
            break
        try:
            identity = _case_id(path.stem)
            raw, raw_revision = _read_case_raw(path, identity, max_bytes=min(remaining, _MAX_CASE_BYTES))
            remaining -= raw_revision[2]
            case, _ = _normalize(raw, identity)
            if project is not None and case["project"] != project:
                continue
            meta = metadata(case)
            status_counts[meta["status"]] += 1
            status_counts["pinned"] += int(meta["pinned"])
            ops = meta["opportunities"]
            all_ops.extend(ops)
            items.append({"id": identity, "title": case["title"][:180], "project": str(case["project"])[:500],
                          "revision": revision(case), "file_revision": raw_revision[-1],
                          "status": meta["status"], "pinned": meta["pinned"],
                          "created_at": meta["created_at"], "touched_at": meta["touched_at"],
                          "superseded_by": meta["superseded_by"], "counts": _counts(ops),
                          "transitions": meta["transitions"][-5:],
                          "recent_opportunities": [{"revision": o["revision"], "offered_at": o["offered_at"],
                              "stages": o["stages"]} for o in ops[-5:]]})
        except (ValueError, OSError, TypeError, RecursionError) as exc:
            errors.append({"id": redact_text(path.stem), "error": redact_text(str(exc))[:300]})
    counts = _counts(all_ops)
    tasks = {o["task_key"] for o in all_ops}
    applied_tasks = {o["task_key"] for o in all_ops if any(e["stage"] == "applied" for e in o["stages"])}
    items.sort(key=lambda i: (not i["pinned"], i["status"] != "active", i["id"]))
    return {"schema_version": "history.knowledge-catalog.v1", "statuses": status_counts,
            "counts": counts, "tracked_tasks": len(tasks), "tasks_with_application": len(applied_tasks),
            "rates": {"review": _rate(counts["reviewed"], counts["offered"]),
                      "application": _rate(counts["applied"], counts["offered"]),
                      "application_after_review": _rate(counts["applied"], counts["reviewed"]),
                      "validated_application": _rate(counts["validated"], counts["applied"]),
                      "task_application": _rate(len(applied_tasks), len(tasks))},
            "items": items, "partial": bool(errors or limited), "limited": limited, "errors": errors,
            "coverage": "tracked_local_case_revision_opportunities_only",
            "basis": "explicit_caller_reports_not_independent_verification",
            "current_verification": "not_performed"}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m history_core knowledge")
    parser.add_argument("--directory", help="Existing problem-case directory")
    sub = parser.add_subparsers(dest="command", required=True)
    stats = sub.add_parser("stats")
    stats.add_argument("--project")
    lifecycle = sub.add_parser("lifecycle")
    lifecycle.add_argument("case_id")
    lifecycle.add_argument("action", choices=("pin", "unpin", "archive", "restore", "supersede"))
    lifecycle.add_argument("--reason", required=True)
    lifecycle.add_argument("--successor")
    observe = sub.add_parser("observe")
    observe.add_argument("--task-id", required=True)
    observe.add_argument("--receipt", required=True)
    report = sub.add_parser("record")
    report.add_argument("case_id")
    report.add_argument("stage", choices=sorted(STAGES))
    report.add_argument("--task-id", required=True)
    report.add_argument("--revision", required=True)
    report.add_argument("--evidence", required=True, help="Short source/test/commit locator, not raw history")
    args = parser.parse_args(argv)
    try:
        if args.command == "stats":
            result = catalog(args.directory, project=args.project)
        elif args.command == "lifecycle":
            result = change_lifecycle(args.directory, args.case_id, args.action, reason=args.reason,
                                      successor=args.successor)
        elif args.command == "observe":
            from .context_cli import read_packet
            result = observe_receipt(args.directory, args.task_id, read_packet(args.receipt))
        else:
            result = record_stage(args.directory, args.task_id, args.case_id, args.revision,
                                  args.stage, evidence=args.evidence)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 1 if result.get("partial") else 0
    except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
        print(json.dumps({"error": redact_text(str(exc))}, ensure_ascii=False), file=sys.stderr)
        return 2

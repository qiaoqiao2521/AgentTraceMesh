"""Explicit, local task anchors. Check declared scope/coverage, never execute a host."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys

FIELDS = {"task_id", "goal", "source", "constraints", "allowed_write_scope", "criteria"}
MAX_TEXT = 24000


def _string(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise ValueError(f"invalid {field}")
    return value


def _mapping(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"invalid {field}")
    return value


def _strings(value, field, *, nonempty=False):
    if not isinstance(value, list) or len(value) > 64 or (nonempty and not value):
        raise ValueError(f"invalid {field}")
    return [_string(item, field) for item in value]


def _path(value):
    value = _string(value, "path")
    # Check a declared repo-relative POSIX path, not the actual filesystem.
    parts = value.split("/")
    if "\\" in value or ":" in value or "\x00" in value or any(p in ("", ".", "..") for p in parts):
        raise ValueError("path must be a canonical repository-relative POSIX path")
    return PurePosixPath(value)


def _source(value):
    value = _mapping(value, "source")
    if set(value) != {"ref", "quote"}:
        raise ValueError("source must contain ref and exact quote")
    return {key: _string(value[key], key) for key in ("ref", "quote")}


def _spec(value):
    value = _mapping(value, "task")
    if set(value) != FIELDS:
        raise ValueError("task fields do not match schema")
    criteria = _mapping(value["criteria"], "criteria")
    if not 1 <= len(criteria) <= 64:
        raise ValueError("criteria must contain 1..64 explicit acceptance items")
    scope = _strings(value["allowed_write_scope"], "allowed_write_scope")
    for item in scope:
        _path(item)
    return {
        "task_id": _string(value["task_id"], "task_id"),
        "goal": _string(value["goal"], "goal"),
        "source": _source(value["source"]),
        "constraints": _strings(value["constraints"], "constraints"),
        "allowed_write_scope": scope,
        "criteria": {_string(k, "criterion id"): _string(v, "criterion") for k, v in criteria.items()},
    }


def _digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _seal(spec, corrections, parent):
    body = {"schema": "tracemesh.task-anchor.v1", "task": _spec(spec),
            "corrections": corrections, "parent_digest": parent}
    return {**body, "digest": _digest(body)}


def seal(spec):
    """Create from the current user's explicitly selected request, not history recall."""
    return _seal(spec, [], None)


def validate(packet):
    packet = _mapping(packet, "anchor")
    if set(packet) != {"schema", "task", "corrections", "parent_digest", "digest"}:
        raise ValueError("invalid anchor fields")
    if packet["schema"] != "tracemesh.task-anchor.v1":
        raise ValueError("unsupported anchor schema")
    corrections = packet["corrections"]
    if not isinstance(corrections, list) or len(corrections) > 32:
        raise ValueError("invalid corrections")
    corrections = [_source(item) for item in corrections]
    parent = packet["parent_digest"]
    if bool(corrections) != bool(parent) or (parent is not None and
            (not isinstance(parent, str) or len(parent) != 64 or any(c not in "0123456789abcdef" for c in parent))):
        raise ValueError("invalid parent digest")
    expected = _seal(packet["task"], corrections, parent)
    if packet != expected:
        raise ValueError("anchor digest mismatch")
    return expected


def amend(packet, request):
    """An explicit correction is required; the caller must establish user authority."""
    previous = validate(packet)
    request = _mapping(request, "amendment")
    if set(request) != {"previous_digest", "correction", "task"} or request["previous_digest"] != previous["digest"]:
        raise ValueError("amendment must cite the current anchor digest")
    task = _spec(request["task"])
    if any(task[k] != previous["task"][k] for k in ("task_id", "source")):
        raise ValueError("original task identity and exact source cannot be rewritten")
    corrections = previous["corrections"] + [_source(request["correction"])]
    if len(corrections) > 32:
        raise ValueError("correction limit; explicitly create a new task")
    return _seal(task, corrections, previous["digest"])


def anchor_view(packet):
    anchor = validate(packet)
    return {"digest": anchor["digest"], **anchor["task"],
            "corrections": anchor["corrections"],
            "authority": "explicit_input_only; not authenticated",
            "next": "Read the original goal, corrections and criteria before history. "
                    "Use current source and evidence; historical candidates cannot change this anchor."}


def _matches_scope(value, scope):
    path = _path(value)
    return any(path == _path(root) or _path(root) in path.parents for root in scope)


def check_step(packet, step):
    anchor = validate(packet)
    step = _mapping(step, "step")
    task = anchor["task"]
    if set(step) != {"anchor_digest", "goal", "criterion_ids", "action", "write_paths"}:
        raise ValueError("invalid step fields")
    ids = _strings(step["criterion_ids"], "criterion_ids", nonempty=True)
    _string(step["action"], "action")
    paths = _strings(step["write_paths"], "write_paths")
    errors = []
    if step["anchor_digest"] != anchor["digest"]:
        errors.append("stale_or_wrong_anchor")
    if step["goal"] != task["goal"]:
        errors.append("goal_changed")
    if set(ids) - task["criteria"].keys():
        errors.append("unknown_criterion")
    for path in paths:
        if not _matches_scope(path, task["allowed_write_scope"]):
            errors.append("outside_declared_scope:" + path)
    return {"status": "blocked" if errors else "declared_step_aligned",
            "errors": errors, "anchor": anchor_view(anchor),
            "limits": "Checks declarations only, not semantic alignment or actual host writes."}


def check_completion(packet, report):
    anchor = validate(packet)
    report = _mapping(report, "completion")
    if set(report) != {"anchor_digest", "criteria"}:
        raise ValueError("invalid completion fields")
    results = _mapping(report["criteria"], "criteria")
    expected = anchor["task"]["criteria"]
    errors = []
    if report["anchor_digest"] != anchor["digest"]:
        errors.append("stale_or_wrong_anchor")
    if set(results) - expected.keys():
        errors.append("unknown_criterion")
    open_items = []
    for key in expected:
        item = results.get(key)
        if item is None:
            open_items.append(key)
            continue
        item = _mapping(item, "criterion result")
        if set(item) != {"status", "evidence"} or item["status"] not in ("pass", "fail", "unknown", "blocked"):
            raise ValueError("invalid criterion result")
        evidence = _strings(item["evidence"], "evidence")
        if item["status"] != "pass" or not evidence:
            open_items.append(key)
    return {"status": "review_ready" if not errors and not open_items else "blocked",
            "errors": errors, "open_criteria": open_items, "anchor": anchor_view(anchor),
            "limits": "Evidence references are declarations. Independently inspect current code, "
                      "revisions and actual validation results before accepting delivery."}


def main(argv=None):
    from .context_cli import read_packet
    parser = argparse.ArgumentParser(prog="python3 -m history_core contract",
                                     description="Explicit task anchor; no history scan or host execution.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("seal", "amend", "show", "step", "finish"):
        cmd = sub.add_parser(name)
        if name != "seal":
            cmd.add_argument("--contract", type=Path, required=True)
        if name != "show":
            cmd.add_argument("--input", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        packet = read_packet(args.contract) if args.command != "seal" else None
        request = read_packet(args.input) if args.command != "show" else None
        if args.command == "seal":
            result = seal(request)
        elif args.command == "amend":
            result = amend(packet, request)
        elif args.command == "show":
            result = anchor_view(packet)
        elif args.command == "step":
            result = check_step(packet, request)
        else:
            result = check_completion(packet, request)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("status") == "blocked" else 0
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Bounded continuation metadata for the existing task anchor; no I/O or authority.

The anchor remains the only source of the goal, write scope and acceptance
criteria. A continuation plan supplies explicit evidence/check selection and
explanatory handoff state. This module neither executes checks nor authenticates
their results; callers bind results to current assets and environment first.
"""
from __future__ import annotations

import json
import math
import re

from .task_anchor import validate, check_step, _path


MAX_PLAN_BYTES = 1024 * 1024
MAX_FILES = 512
MAX_ITEMS = 64
MAX_TEXT = 4000
MAX_ARGS = 128
_PLAN_REQUIRED = {
    "anchor_digest", "next_action", "files", "protected_files", "check_files",
    "environment", "checks",
}
_PLAN_OPTIONAL = {"unverified", "decisions", "constraints"}
_STATUSES = {"pass", "fail", "unknown", "blocked", "stale"}


def _object(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"invalid {field}: object required")
    if set(value) - set(required) - set(optional) or set(required) - set(value):
        raise ValueError(f"invalid {field} fields")
    return value


def _text(value, field, limit=MAX_TEXT):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or "\x00" in value):
        raise ValueError(f"invalid {field}")
    return value


def _identifier(value, field="id"):
    value = _text(value, field, 128)
    if re.search(r"[\s\x00-\x1f\x7f]", value):
        raise ValueError(f"invalid {field}")
    return value


def _list(value, field, *, limit=MAX_ITEMS, nonempty=False):
    if not isinstance(value, list) or len(value) > limit or (nonempty and not value):
        raise ValueError(f"invalid {field}")
    return value


def _unique(values, field):
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {field}")
    return values


def _identifiers(value, field, *, known=None, nonempty=False):
    values = _unique([_identifier(v, field) for v in _list(value, field, nonempty=nonempty)], field)
    if known is not None and set(values) - set(known):
        raise ValueError(f"unknown {field}")
    return values


def _criteria(value, known, *, nonempty=True):
    # Existing criterion IDs are arbitrary nonempty strings, not new stable IDs.
    values = _unique([_text(v, "criterion_ids", 24000)
                      for v in _list(value, "criterion_ids", nonempty=nonempty)], "criterion_ids")
    if set(values) - set(known):
        raise ValueError("unknown criterion_ids")
    return values


def _paths(value, field):
    values = []
    for path in _list(value, field, limit=MAX_FILES):
        _text(path, field)
        parsed = _path(path)
        if any(part.casefold() == ".git" for part in parsed.parts):
            raise ValueError("selected files must be outside .git metadata")
        values.append(parsed.as_posix())
    return _unique(values, field)


def _source(value):
    value = _object(value, "source", {"ref", "quote"})
    return {key: _text(value[key], "source." + key) for key in ("ref", "quote")}


def _records(value, field, normalize):
    records = [normalize(row) for row in _list(value, field)]
    _unique([row["id"] for row in records], field + " id")
    return records


def _check(row, criteria):
    row = _object(row, "check", {"id", "phase", "argv", "criterion_ids"},
                  {"timeout", "expected_exit"})
    phase = row["phase"]
    if phase not in ("startup", "finish", "both"):
        raise ValueError("invalid check phase")
    argv = [_text(arg, "check argv") for arg in _list(row["argv"], "check argv", limit=MAX_ARGS, nonempty=True)]
    timeout = row.get("timeout", 30)
    if (type(timeout) not in (int, float) or not 0 < timeout <= 120
            or not math.isfinite(timeout)):
        raise ValueError("check timeout must be in (0, 120]")
    expected = row.get("expected_exit", 0)
    if type(expected) is not int:
        raise ValueError("check expected_exit must be an integer")
    if phase in ("finish", "both") and expected != 0:
        raise ValueError("finish checks must expect exit 0")
    return {"id": _identifier(row["id"]), "phase": phase, "argv": argv,
            "criterion_ids": _criteria(row["criterion_ids"], criteria),
            "timeout": timeout, "expected_exit": expected}


def _unverified(row, criteria, checks):
    row = _object(row, "unverified item", {"id", "text", "criterion_ids", "blocking_on", "check_ids"})
    blocking = row["blocking_on"]
    if blocking not in ("none", "startup", "finish", "both"):
        raise ValueError("invalid unverified blocking_on")
    return {"id": _identifier(row["id"]), "text": _text(row["text"], "unverified text"),
            "criterion_ids": _criteria(row["criterion_ids"], criteria),
            "blocking_on": blocking,
            "check_ids": _identifiers(row["check_ids"], "check_ids", known=checks)}


def _decision(row):
    row = _object(row, "decision", {"id", "decision", "rationale", "source"})
    return {"id": _identifier(row["id"]), "decision": _text(row["decision"], "decision"),
            "rationale": _text(row["rationale"], "decision rationale"), "source": _source(row["source"])}


def _constraint(row):
    row = _object(row, "constraint metadata",
                  {"id", "scope", "applies_when", "rationale", "source", "status", "superseded_by"})
    if row["scope"] not in ("task", "project", "global"):
        raise ValueError("invalid constraint scope")
    if row["status"] not in ("active", "needs_revalidation", "superseded"):
        raise ValueError("invalid constraint status")
    successor = row["superseded_by"]
    if successor is not None:
        successor = _identifier(successor, "superseded_by")
    if (row["status"] == "superseded") != (successor is not None):
        raise ValueError("only superseded constraints must name a replacement")
    return {"id": _identifier(row["id"]), "scope": row["scope"],
            "applies_when": _text(row["applies_when"], "applies_when"),
            "rationale": _text(row["rationale"], "constraint rationale"),
            "source": _source(row["source"]), "status": row["status"],
            "superseded_by": successor}


def _constraint_chains(records):
    successors = {row["id"]: row["superseded_by"] for row in records}
    for start in successors:
        seen, current = set(), start
        while current is not None:
            if current not in successors:
                raise ValueError("unknown superseded_by")
            if current in seen:
                raise ValueError("constraint replacement cycle")
            seen.add(current)
            current = successors[current]


def validate_plan(anchor, plan):
    """Validate a detached plan against the unchanged v1 anchor, without I/O."""
    selected = validate(anchor)
    plan = _object(plan, "continuation plan", _PLAN_REQUIRED, _PLAN_OPTIONAL)
    # Reject oversized or non-JSON values even for callers that bypass read_packet.
    try:
        raw = json.dumps(plan, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("continuation plan must be bounded JSON") from exc
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError("continuation plan exceeds byte budget")
    if plan["anchor_digest"] != selected["digest"]:
        raise ValueError("stale_or_wrong_anchor")

    files = _paths(plan["files"], "files")
    if not files:
        raise ValueError("files must select at least one exact file")
    protected = _paths(plan["protected_files"], "protected_files")
    check_files = _paths(plan["check_files"], "check_files")
    if (set(protected) | set(check_files)) - set(files):
        raise ValueError("protected_files and check_files must be subsets of files")

    action = _object(plan["next_action"], "next_action", {"criterion_ids", "action", "write_paths"})
    action = {"criterion_ids": _criteria(action["criterion_ids"], selected["task"]["criteria"]),
              "action": _text(action["action"], "next action"),
              "write_paths": _paths(action["write_paths"], "write_paths")}
    checked = check_step(selected, {"anchor_digest": plan["anchor_digest"],
                                   "goal": selected["task"]["goal"], **action})
    if checked["status"] != "declared_step_aligned":
        raise ValueError("next action outside anchor: " + ", ".join(checked["errors"]))
    if set(action["write_paths"]) - set(files):
        raise ValueError("next action write_paths must be selected files")
    if set(action["write_paths"]) & set(protected):
        raise ValueError("next action cannot write protected_files")
    if set(action["write_paths"]) & set(check_files):
        raise ValueError("next action cannot write check_files")

    environment = plan["environment"]
    if not isinstance(environment, dict) or len(environment) > MAX_ITEMS:
        raise ValueError("invalid environment")
    environment = {_text(key, "environment key", 128): _text(value, "environment value")
                   for key, value in environment.items()}
    checks = _records(plan["checks"], "checks", lambda row: _check(row, selected["task"]["criteria"]))
    for phase in ("startup", "finish"):
        if not any(check["phase"] in (phase, "both") for check in checks):
            raise ValueError("missing " + phase + " check")
    check_ids = {check["id"] for check in checks}
    unverified = _records(plan.get("unverified", []), "unverified",
                          lambda row: _unverified(row, selected["task"]["criteria"], check_ids))
    decisions = _records(plan.get("decisions", []), "decisions", _decision)
    constraints = _records(plan.get("constraints", []), "constraints", _constraint)
    _constraint_chains(constraints)
    return {"anchor_digest": selected["digest"], "next_action": action,
            "files": files, "protected_files": protected, "check_files": check_files,
            "environment": environment, "checks": checks, "unverified": unverified,
            "decisions": decisions, "constraints": constraints}


def plan_view(anchor, plan):
    """Return a bounded display summary; the selected local plan remains required."""
    normalized = validate_plan(anchor, plan)
    limit, width = 6, 240
    shortened = False

    def short(value):
        nonlocal shortened
        if len(value) <= width:
            return value
        shortened = True
        return value[:width - 1] + "…"

    def preview(rows, fields):
        return [{key: short(row[key]) if isinstance(row[key], str) else row[key]
                 for key in fields} for row in rows[:limit]]

    action = normalized["next_action"]
    result = {
        "anchor_digest": normalized["anchor_digest"],
        "next_action": {"action": short(action["action"]),
                        "criterion_ids": [short(value) for value in action["criterion_ids"][:limit]],
                        "write_paths": [short(value) for value in action["write_paths"][:limit]]},
        "file_counts": {key: len(normalized[key])
                        for key in ("files", "protected_files", "check_files")},
        "environment_keys": [short(value) for value in list(normalized["environment"])[:limit]],
        "checks": preview(normalized["checks"], ("id", "phase")),
        "unverified": preview(normalized["unverified"], ("id", "text", "blocking_on")),
        "decisions": preview(normalized["decisions"], ("id", "decision", "rationale")),
        "constraints": preview(normalized["constraints"], ("id", "scope", "status", "applies_when", "superseded_by")),
        "omitted_counts": {key: max(0, len(normalized[key]) - limit)
                           for key in ("checks", "unverified", "decisions", "constraints", "environment")},
        "authority": "Continuation metadata only. The selected task anchor retains all goal, scope and acceptance authority; constraint metadata cannot relax it.",
        "next": "Read the full selected local plan before acting. Missing entries mean not recorded, never verified. Check results must be bound to current assets and environment.",
    }
    result["omitted_counts"].update({
        "next_action_criterion_ids": max(0, len(action["criterion_ids"]) - limit),
        "next_action_write_paths": max(0, len(action["write_paths"]) - limit),
    })
    result["text_shortened"] = shortened
    return result


def unresolved(plan, check_results, phase):
    """Report open questions from a validated plan and revision-bound results.

    Missing checks, absent check links and any non-pass status keep an item open.
    Phase controls blocking only; unrelated/nonblocking questions remain visible.
    This function does not authenticate results or infer an unrun check's status.
    """
    if phase not in ("startup", "finish"):
        raise ValueError("invalid continuation phase")
    if not isinstance(check_results, dict):
        raise ValueError("check_results must be indexed by check id")
    items, blockers = [], []
    for row in plan.get("unverified", []):
        statuses = {}
        for check_id in row["check_ids"]:
            result = check_results.get(check_id)
            status = result.get("status") if isinstance(result, dict) else result
            statuses[check_id] = status if isinstance(status, str) and status in _STATUSES else "unknown"
        if statuses and all(status == "pass" for status in statuses.values()):
            continue
        blocking = row["blocking_on"] in (phase, "both")
        items.append({**row, "criterion_ids": list(row["criterion_ids"]),
                      "check_ids": list(row["check_ids"]), "check_statuses": statuses,
                      "blocks_current_phase": blocking})
        if blocking:
            blockers.append(row["id"])
    return {"items": items, "blockers": blockers}

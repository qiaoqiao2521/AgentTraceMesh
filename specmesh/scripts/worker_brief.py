"""Bounded, read-only NOW-style view of an explicitly selected SpecMesh state."""
import json
import re
import sys

LIMIT = 1024 * 1024
FIELDS = ("declared_status", "next_steps", "blockers", "constraints", "success_criteria", "goals", "evidence")


def visible(value):
    return "".join(c if c.isprintable() else " " for c in str(value))


def render(state):
    if not isinstance(state, dict) or state.get("schema_version") != "specmesh.project-state.v1":
        raise ValueError("unsupported state schema")
    if state.get("state") not in {"observed", "unknown", "blocked", "ambiguous"}:
        raise ValueError("invalid state")
    base, task = state["baseline"], state["task"]
    head = base.get("observed_head")
    expected = base.get("expected_head")
    current = isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) and head == expected and base.get("head_matches") is True
    lines = ["# Worker brief (derived; not execution authority)",
             "state: " + state["state"], "head: " + visible(head)[:80],
             "head_matches: " + str(bool(current)).lower(),
             "task: " + visible(task.get("path"))[:240],
             "task_state: " + visible(task.get("state"))[:40],
             "Recheck current source and handoff before execution; never edit this output."]
    safe = state["state"] == "observed" and current and task.get("state") == "selected"
    lines.append("source_selection: " + ("observed" if safe else "unresolved; do not infer next action"))
    for key in FIELDS:
        rows = state[key]
        if not isinstance(rows, list):
            raise ValueError("invalid field")
        lines.append("## " + key)
        shown = 0
        for row in rows[:4]:
            source = row["source"]
            loc = f"{visible(source['path'])}:{visible(source['line_start'])} sha256:{visible(source['sha256'])}"
            text = visible(row["text"])
            if len(text) > 280 or len(loc) > 240:
                continue
            lines.append(f"- {text} [{visible(row['authority'])[:40]}; {loc}]")
            shown += 1
        if len(rows) > shown:
            lines.append(f"- {len(rows)-shown} omitted; read selected source state for full context")
        elif not rows:
            lines.append("- no source statements; not proof of absence")
    issues = state["issues"]
    lines.append("## Issues")
    for issue in issues[:5]:
        lines.append("- " + visible(issue["code"])[:100] + ": " + visible(issue["message"])[:200])
    if len(issues) > 5:
        lines.append("- more issues; read full state")
    if len(lines) > 60:
        raise ValueError("brief exceeded line limit")
    return "\n".join(lines) + "\n", bool(safe)


def main():
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("state too large")
        text, safe = render(json.loads(raw))
        sys.stdout.write(text)
        return 0 if safe else 3
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        print("worker brief rejected; read the current project state", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

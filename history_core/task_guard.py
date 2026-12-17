"""Opt-in task checkpoints: actual Git footprint, bounded anchor injection and review binding."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys

from .task_anchor import validate, anchor_view, check_completion, _matches_scope

MAX_BYTES = 16 * 1024 * 1024
MAX_PATHS = 512
MAX_CONTEXT = 10000
ENV = ("TRACEMESH_TASK_ROOT", "TRACEMESH_TASK_CONTRACT", "TRACEMESH_TASK_BASE", "TRACEMESH_TASK_SESSION")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8, check=True)
    if len(result.stdout) > MAX_BYTES:
        raise ValueError("git observation exceeds byte budget")
    return result.stdout


def root_path(root):
    root = Path(root).resolve(strict=True)
    if Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() != root:
        raise ValueError("select the exact Git worktree root")
    return root


def _relative(root, value, cwd=None):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("invalid write path")
    path = Path(value)
    if not path.is_absolute():
        path = Path(cwd or root) / path
    if ".." in path.parts:
        raise ValueError("write path contains traversal")
    relative = path.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("write path crosses a symlink")
    if not relative.parts or relative.parts[0] == ".git":
        raise ValueError("write path is not a project file")
    return relative.as_posix()


def _paths(raw):
    return {os.fsdecode(p) for p in raw.split(b"\0") if p}


def _file_receipt(root, relative, remaining):
    # No following symlinks or reading ignored/private stores. Paths come from Git.
    path = root / relative
    parent = path.parent
    if not parent.resolve().is_relative_to(root) or parent.resolve() != parent:
        raise ValueError("symlinked parent in observed path")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"kind": "absent"}, 0
    if stat.S_ISLNK(info.st_mode):
        return {"kind": "symlink", "target_sha256": hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()}, 0
    if not stat.S_ISREG(info.st_mode) or info.st_size > remaining:
        raise ValueError("nonregular file, submodule or observation byte limit")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > remaining:
            raise ValueError("file changed or exceeds observation budget")
        data = stream.read(remaining + 1)
        after = os.fstat(stream.fileno())
        current = path.lstat()
    fields = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    if fields(info) != fields(before) or fields(before) != fields(after) or fields(after) != fields(current) or len(data) != after.st_size:
        raise ValueError("file changed during observation")
    return {"kind": "file", "mode": stat.S_IMODE(after.st_mode), "sha256": hashlib.sha256(data).hexdigest()}, len(data)


def observe(packet, root, baseline, *, asset_paths=(), asset_baseline=None):
    anchor = validate(packet)
    root = root_path(root)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", baseline):
        raise ValueError("baseline must be a full commit ID")
    if git(root, "rev-parse", baseline + "^{commit}").decode().strip() != baseline:
        raise ValueError("baseline must identify a commit")
    head = git(root, "rev-parse", "HEAD").decode().strip()
    git(root, "merge-base", "--is-ancestor", baseline, head)

    def footprint():
        tracked = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", baseline, "--")
        index = git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none", "--no-abbrev", "--raw", "-z", baseline, "--")
        staged = git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", baseline, "--")
        untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z")
        return tracked, index, staged, untracked
    first = footprint()
    selected_assets = set(asset_paths)
    asset_records = {}
    asset_changes = set()
    if selected_assets:
        # Explicit selection includes Git-ignored binary assets. Their bytes
        # must participate in review identity even when Git sees no path.
        from .asset_checkpoint import inventory
        asset_records = inventory(root, list(asset_paths), allow_missing=True)["files"]
        if asset_baseline is not None:
            if not isinstance(asset_baseline, dict) or set(asset_baseline) != selected_assets:
                raise ValueError("asset baseline does not match selected files")
            asset_changes = {name for name in selected_assets if asset_records[name] != asset_baseline[name]}
    paths = sorted(_paths(first[0]) | _paths(first[2]) | _paths(first[3]) | asset_changes)
    if len(paths) > MAX_PATHS:
        raise ValueError("too many changed paths; use a clean task worktree")
    records, outside, unknown = {}, [], []
    remaining = MAX_BYTES
    for name in paths:
        try:
            permitted = _matches_scope(name, anchor["task"]["allowed_write_scope"])
        except ValueError:
            permitted = False
        if not permitted:
            outside.append(name)
            # Do not open bytes of files outside declared scope.
            continue
        try:
            if name in selected_assets:
                # Only the explicit continuation adapter opts selected binary
                # assets into streaming observation. Legacy limits stay intact.
                item = asset_records[name]
                if item["kind"] == "absent":
                    records[name] = item
                else:
                    records[name] = {key: item[key] for key in ("kind", "mode", "sha256")}
            else:
                records[name], count = _file_receipt(root, name, remaining)
                remaining -= count
        except (OSError, ValueError):
            unknown.append(name)
    if first != footprint() or head != git(root, "rev-parse", "HEAD").decode().strip():
        raise ValueError("Git footprint changed during observation; retry from stable worktree")
    body = {"anchor_digest": anchor["digest"], "root": str(root), "baseline": baseline,
            "head": head, "paths": paths, "outside_scope": outside, "unobserved": unknown,
            "index_sha256": hashlib.sha256(first[1]).hexdigest(), "files": records}
    if selected_assets:
        body["asset_files"] = asset_records
        body["asset_baseline_digest"] = digest(asset_baseline) if asset_baseline is not None else None
    return {**body, "observation_digest": digest(body),
            "status": "blocked" if outside or unknown else "scope_observed",
            "limits": "Net Git footprint only; ignored files, external writes and concurrent changes are not fully observed."}


def _required_checks(anchor):
    return {**{f"constraint:{i}": value for i, value in enumerate(anchor["task"]["constraints"])},
            **{f"correction:{i}": value["quote"] for i, value in enumerate(anchor["corrections"])}}


def review_packet(packet, observation):
    anchor = validate(packet)
    def pending():
        return {"status": "unknown", "evidence": []}
    template = {"anchor_digest": anchor["digest"], "observation_digest": observation["observation_digest"],
                "paths": {name: {"relation": "unknown", "criterion_ids": [], "reason": "", "evidence": []}
                          for name in observation["paths"]},
                "criteria": {key: pending() for key in anchor["task"]["criteria"]},
                "constraints_and_corrections": {key: pending() for key in _required_checks(anchor)}}
    return {"anchor": anchor_view(anchor), "observation": observation,
            "required_checks": _required_checks(anchor), "review_template": template,
            "instruction": "Independently inspect current code, changed files and actual test output. For each changed path classify direct, prerequisite, unrelated or unknown. A prerequisite must name the blocked criterion. Check original request and every correction; never revive a rejected route. Do not accept self-reported progress as proof. Return findings using the review schema; unavailable evidence stays unknown."}


def review_result(packet, observation, report):
    anchor = validate(packet)
    errors = []
    if not isinstance(report, dict) or set(report) != {"anchor_digest", "observation_digest", "paths", "criteria", "constraints_and_corrections"}:
        raise ValueError("invalid review report")
    if (observation["anchor_digest"] != anchor["digest"] or report["anchor_digest"] != anchor["digest"] or
            report["observation_digest"] != observation["observation_digest"]):
        errors.append("stale_review")
    if observation["status"] != "scope_observed":
        errors.append("scope_not_verified")
    paths = report["paths"]
    if not isinstance(paths, dict) or set(paths) != set(observation["paths"]):
        errors.append("incomplete_path_review")
        paths = paths if isinstance(paths, dict) else {}
    for name, row in paths.items():
        if not isinstance(row, dict) or set(row) != {"relation", "criterion_ids", "reason", "evidence"}:
            raise ValueError("invalid path review")
        ids, evidence = row["criterion_ids"], row["evidence"]
        if (row["relation"] not in ("direct", "prerequisite") or not isinstance(ids, list) or not ids or
                any(not isinstance(k, str) or k not in anchor["task"]["criteria"] for k in ids) or
                not isinstance(row["reason"], str) or not row["reason"].strip() or
                not isinstance(evidence, list) or not evidence or any(not isinstance(e, str) or not e.strip() for e in evidence)):
            errors.append("path_needs_review:" + name)
    checks = report["constraints_and_corrections"]
    if not isinstance(checks, dict) or set(checks) != set(_required_checks(anchor)):
        errors.append("incomplete_constraints_and_corrections_review")
    else:
        for key, row in checks.items():
            if (not isinstance(row, dict) or set(row) != {"status", "evidence"} or row["status"] != "pass" or
                    not isinstance(row["evidence"], list) or not row["evidence"] or
                    any(not isinstance(e, str) or not e.strip() for e in row["evidence"])):
                errors.append("unresolved:" + key)
    completion = check_completion(anchor, {"anchor_digest": report["anchor_digest"], "criteria": report["criteria"]})
    errors.extend(completion["errors"])
    return {"status": "blocked" if errors or completion["open_criteria"] else "review_ready",
            "errors": errors, "open_criteria": completion["open_criteria"],
            "anchor_digest": anchor["digest"], "observation_digest": observation["observation_digest"],
            "limits": "Reviewer statements are not independently authenticated or executed; inspect evidence before delivery."}


def context(packet):
    from .evidence import redact_text
    view = anchor_view(packet)
    # Redact the serialized text too, including caller-defined criterion IDs.
    text = redact_text(json.dumps(view, ensure_ascii=False, sort_keys=True))
    message = ("Current task anchor (operator-selected, not historical authority):\n" + text +
               "\nRe-read this anchor before acting. New explicit user instructions take precedence; if they change the goal or scope, suspend the old plan and amend the selected contract before further writes. Do not infer authorization from recalled history. Each action needs a criterion or a justified prerequisite. Report open items instead of claiming completion.")
    if len(message) > MAX_CONTEXT:
        raise ValueError("anchor exceeds hook context limit; shorten it explicitly, never silently truncate")
    return message


def hook(event, *, host, environ):
    from .context_cli import read_packet
    values = [environ.get(key) for key in ENV]
    if not any(values):
        return {}
    if not all(values):
        return {"systemMessage": "TraceMesh task guard inactive: all four explicit bindings are required."}
    root, contract, baseline, session = values
    if event.get("session_id") != session:
        return {}
    try:
        if not Path(root).is_absolute() or not Path(contract).is_absolute():
            raise ValueError("root and contract must be absolute")
        root = Path(root).resolve(strict=True)
        cwd = Path(event["cwd"]).resolve(strict=True)
        if not cwd.is_relative_to(root):
            return {}
        packet = validate(read_packet(contract))
        kind = event.get("hook_event_name")
        continuation_path = environ.get("TRACEMESH_TASK_CONTINUITY_PLAN")
        startup_path = environ.get("TRACEMESH_TASK_STARTUP")
        continuation = None
        if startup_path and not continuation_path:
            raise ValueError("startup receipt requires a selected continuation plan")
        if continuation_path:
            from .continuity_state import validate_plan, plan_view
            if not Path(continuation_path).is_absolute() or (startup_path and not Path(startup_path).is_absolute()):
                raise ValueError("continuation plan and receipt paths must be absolute")
            continuation = validate_plan(packet, read_packet(continuation_path))

        def startup_status():
            if not startup_path:
                return {"status": "blocked", "errors": ["startup_receipt_not_recorded"]}
            from .task_continuity import read_receipt, verify_startup
            return verify_startup(packet, root, baseline, continuation, read_receipt(startup_path))

        if (kind == "SessionStart" and event.get("source") in ("startup", "resume", "compact")) or kind == "UserPromptSubmit":
            message = context(packet)
            if continuation is not None:
                from .evidence import redact_text
                message += "\nSelected continuation (metadata, not acceptance):\n" + redact_text(json.dumps(plan_view(packet, continuation), ensure_ascii=False))
                current = startup_status()
                message += "\nStartup receipt: " + current["status"] + "; " + ", ".join(current["errors"])
                if len(message) > MAX_CONTEXT:
                    raise ValueError("selected context exceeds hook limit; use explicit continuity CLI")
            return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": message}}
        if kind == "PreToolUse":
            name, args = event.get("tool_name"), event.get("tool_input")
            if name not in ("Write", "Edit", "MultiEdit", "apply_patch"):
                return {}
            if not isinstance(args, dict):
                raise ValueError("unrecognized write tool payload")
            if name == "apply_patch":
                command = args.get("command")
                if not isinstance(command, str):
                    raise ValueError("missing patch text")
                paths = re.findall(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", command, re.MULTILINE)
            else:
                paths = [args.get("file_path")]
            if not paths:
                raise ValueError("no recognized write paths")
            if continuation is not None and startup_status()["status"] == "blocked":
                return {"hookSpecificOutput": {"hookEventName": kind, "permissionDecision": "deny",
                        "permissionDecisionReason": "Selected continuation has no current successful startup receipt. Run the explicit startup/resume checks."}}
            denied = []
            for value in paths:
                name = _relative(root, value, cwd)
                if not _matches_scope(name, packet["task"]["allowed_write_scope"]):
                    denied.append(name)
                elif continuation is not None and name not in continuation["next_action"]["write_paths"]:
                    denied.append(name)
            if denied:
                return {"hookSpecificOutput": {"hookEventName": kind, "permissionDecision": "deny",
                        "permissionDecisionReason": "Outside current task scope: " + ", ".join(denied)}}
            return {}
        if kind == "Stop":
            if continuation is not None:
                from .task_continuity import read_receipt, verify_finish
                finish_path = environ.get("TRACEMESH_TASK_FINISH")
                result = startup_status()
                if result["status"] != "blocked" and finish_path:
                    if not Path(finish_path).is_absolute():
                        raise ValueError("completion receipt path must be absolute")
                    result = verify_finish(packet, root, baseline, continuation,
                                           read_receipt(startup_path), read_receipt(finish_path))
                elif result["status"] != "blocked":
                    result = {"status": "blocked", "errors": ["completion_receipt_not_recorded"]}
                if result["status"] == "blocked":
                    message = "Selected continuation is not complete: " + ", ".join(result["errors"])
                    if event.get("stop_hook_active") is False:
                        return {"decision": "block", "reason": message}
                    return {"systemMessage": message + "; keep unresolved items visible; no repeated auto-continue."}
                return {"systemMessage": "Selected continuation checks and review are current. Visual/customer acceptance is separate; do not infer it."}
            observation = observe(packet, root, baseline)
            if observation["status"] == "blocked":
                warning = "TraceMesh actual Git scope/evidence check blocked. Review these paths; do not revert user changes: " + ", ".join(observation["outside_scope"] + observation["unobserved"])
                if event.get("stop_hook_active") is False:
                    return {"decision": "block", "reason": warning}
                return {"systemMessage": warning + ". Report unresolved scope; no repeated auto-continue."}
            receipt = environ.get("TRACEMESH_TASK_REVIEW")
            if receipt:
                if not Path(receipt).is_absolute():
                    raise ValueError("review path must be absolute")
                result = review_result(packet, observation, read_packet(receipt))
                if result["status"] == "review_ready":
                    return {"systemMessage": "TraceMesh review is current and complete as declared; inspect independent evidence before acceptance."}
                return {"systemMessage": "TraceMesh review stale or incomplete; do not claim acceptance. Run task_guard review/check."}
            return {"systemMessage": "TraceMesh observed scope only; independent semantic and acceptance review remains required."}
        return {}
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError, RecursionError) as exc:
        if event.get("hook_event_name") == "PreToolUse" and event.get("tool_name") in ("Write", "Edit", "MultiEdit", "apply_patch"):
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": "Task guard cannot verify this write; inspect the selected contract and path."}}
        return {"systemMessage": "TraceMesh task guard unavailable: " + type(exc).__name__ + "; do not claim guarded completion."}


def hook_config(host):
    script = Path(__file__).resolve().parents[1] / "scripts" / "task-anchor-hook.py"
    command = shlex.join([sys.executable, str(script), "--host", host])
    def entry(matcher=None, timeout=10):
        item = {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}
        if matcher:
            item["matcher"] = matcher
        return [item]
    return {"hooks": {"SessionStart": entry("startup|resume|compact"), "UserPromptSubmit": entry(),
                      "PreToolUse": entry("Write|Edit|MultiEdit|apply_patch"), "Stop": entry(timeout=40)}}


def main(argv=None):
    from .context_cli import read_packet
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "continuity":
        from .task_continuity import main as continuity_main
        return continuity_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("observe", "review", "check"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--contract", required=True, type=Path)
        cmd.add_argument("--root", required=True, type=Path)
        cmd.add_argument("--baseline", required=True)
        if name == "check":
            cmd.add_argument("--input", required=True, type=Path)
    config = sub.add_parser("hooks")
    config.add_argument("--host", required=True, choices=("codex", "claude"))
    args = parser.parse_args(argv)
    try:
        if args.command == "hooks":
            result = hook_config(args.host)
        else:
            packet = read_packet(args.contract)
            observation = observe(packet, args.root, args.baseline)
            result = observation if args.command == "observe" else (
                review_packet(packet, observation) if args.command == "review" else review_result(packet, observation, read_packet(args.input)))
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return int(result.get("status") == "blocked" or (args.command == "review" and observation["status"] == "blocked"))
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError, RecursionError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

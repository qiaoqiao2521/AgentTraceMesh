"""Explicit continuation runner; historical readers never invoke this adapter.

The selected task anchor remains the sole authority for scope and criteria. This
module executes only a caller-selected recipe with --execute, captures actual
process receipts, and binds them to current files. Receipts are not signatures,
proof of checker correctness, visual acceptance, or a host sandbox.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from . import asset_checkpoint as assets
from .continuity_state import plan_view, unresolved, validate_plan
from .task_anchor import validate
from .task_guard import digest, observe, review_packet, review_result, root_path

START_SCHEMA = "tracemesh.task-startup.v1"
FINISH_SCHEMA = "tracemesh.task-finish.v1"
MAX_LOG_BYTES = 1024 * 1024
MAX_RECEIPT_BYTES = 8 * 1024 * 1024


def _seal(body):
    result = {**body, "receipt_digest": digest(body)}
    if len(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False).encode("utf-8")) > MAX_RECEIPT_BYTES:
        raise ValueError("continuation receipt exceeds byte budget")
    return result


def read_receipt(path):
    from .context_cli import read_packet
    return read_packet(path, limit=MAX_RECEIPT_BYTES)


def _receipt(value, schema):
    if (not isinstance(value, dict) or value.get("schema") != schema
            or value.get("receipt_digest") != digest({k: v for k, v in value.items() if k != "receipt_digest"})):
        raise ValueError("invalid or modified continuation receipt")
    return value


def _external(root, value):
    path = Path(value).absolute()
    if path.resolve().is_relative_to(root) or path.is_relative_to(root):
        raise ValueError("continuation receipts/checkpoints/pointers must be outside the worktree")
    return path


def _file_identity(path):
    path = Path(path).resolve(strict=True)
    current = assets.inventory(path.parent, [path.name])
    return {"path": str(path), **current["files"][path.name]}


def _binding(plan, root):
    """Bind explicit checker files, executable bytes and relevant declared versions."""
    tools, script_arguments = {}, {}
    for check in plan["checks"]:
        command = check["argv"][0]
        if "/" in command or "\\" in command:
            executable = Path(command)
            if not executable.is_absolute():
                executable = root / executable
        else:
            search_path = os.pathsep.join(str(Path(entry) if Path(entry).is_absolute() else root / entry)
                                          for entry in os.environ.get("PATH", os.defpath).split(os.pathsep))
            executable = shutil.which(command, path=search_path)
            if executable is None:
                raise ValueError("check executable is unavailable: " + command)
        tools[check["id"]] = _file_identity(executable)
        scripts = []
        # Bind directly named scripts as well as the interpreter. Imports and
        # runtime-discovered dependencies still require explicit check_files.
        for argument in check["argv"][1:]:
            if Path(argument).suffix.lower() not in (".py", ".pyw", ".sh", ".js", ".mjs", ".cjs", ".ps1", ".rb"):
                continue
            candidate = Path(argument)
            if not candidate.is_absolute():
                candidate = root / candidate
            if candidate.is_file():
                scripts.append(_file_identity(candidate))
        script_arguments[check["id"]] = scripts
    modules = ("task_continuity.py", "continuity_state.py", "task_guard.py",
               "task_anchor.py", "asset_checkpoint.py")
    runtime = {name: _file_identity(Path(__file__).with_name(name))["sha256"] for name in modules}
    check_files = assets.inventory(root, plan["check_files"], allow_missing=False)["files"] if plan["check_files"] else {}
    return {"declared_environment": plan["environment"],
            "runtime": {"python": sys.version, "platform": platform.system(), "modules": runtime},
            "executables": tools, "script_arguments": script_arguments, "check_files": check_files}


def _inventory(plan, root):
    return assets.inventory(root, plan["files"], allow_missing=True)


def _observe(anchor, plan, root, baseline, asset_baseline=None):
    return observe(anchor, root, baseline, asset_paths=plan["files"], asset_baseline=asset_baseline)


def _selected_checks(plan, phase):
    return [check for check in plan["checks"] if check["phase"] in (phase, "both")]


def _stop_process(process):
    if process is None:
        return
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.kill()
    process.wait(timeout=5)


def _run(check, root, executable):
    """Run a selected argv without a shell; bound time and captured log storage."""
    started = time.monotonic()
    status, reason, returncode = "unknown", None, None
    with tempfile.TemporaryFile() as output:
        process = None
        try:
            process = subprocess.Popen([executable, *check["argv"][1:]], cwd=root, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT,
                                       start_new_session=os.name == "posix")
            while process.poll() is None:
                if time.monotonic() - started > check["timeout"]:
                    reason = "timeout"
                    break
                if os.fstat(output.fileno()).st_size > MAX_LOG_BYTES:
                    reason = "output_limit"
                    break
                time.sleep(0.02)
            if reason:
                _stop_process(process)
            returncode = process.wait(timeout=5)
            if os.name == "posix":
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    pass
                else:
                    reason = reason or "background_processes"
                    _stop_process(process)
            size = os.fstat(output.fileno()).st_size
            if size > MAX_LOG_BYTES:
                reason = reason or "output_limit"
            status = "pass" if reason is None and returncode == check["expected_exit"] else "fail"
        except (OSError, subprocess.SubprocessError) as exc:
            reason = type(exc).__name__
            _stop_process(process)
        output.seek(0)
        content = output.read(MAX_LOG_BYTES)
    from .evidence import redact_text
    return {"status": status, "returncode": returncode, "expected_exit": check["expected_exit"],
            "reason": reason, "duration_seconds": round(time.monotonic() - started, 3),
            "output_sha256": hashlib.sha256(content).hexdigest(),
            "output_excerpt": redact_text(content[-4096:].decode("utf-8", errors="replace")),
            "output_complete": reason != "output_limit"}


def _checks(plan, root, phase, binding):
    return {check["id"]: _run(check, root, binding["executables"][check["id"]]["path"])
            for check in _selected_checks(plan, phase)}


def _passed(plan, results, phase):
    expected = {check["id"]: check for check in _selected_checks(plan, phase)}
    if not isinstance(results, dict) or set(results) != set(expected):
        return False
    return all(isinstance(results[key], dict) and results[key].get("status") == "pass"
               and results[key].get("returncode") == check["expected_exit"]
               and results[key].get("expected_exit") == check["expected_exit"]
               and results[key].get("reason") is None and results[key].get("output_complete") is True
               for key, check in expected.items())


def start(anchor, root, baseline, plan, checkpoint, *, execute=False, pointer=None):
    anchor = validate(anchor)
    plan = validate_plan(anchor, plan)
    root = root_path(root)
    if not execute:
        return {"status": "blocked", "errors": ["explicit_execution_required"], "plan": plan_view(anchor, plan)}
    checkpoint = _external(root, checkpoint)
    pointer = _external(root, pointer) if pointer is not None else None
    previous = assets.read_pointer(pointer) if pointer is not None else None
    before = _inventory(plan, root)
    binding = _binding(plan, root)
    observation = _observe(anchor, plan, root, baseline, before["files"])
    if observation["status"] != "scope_observed":
        return {"status": "blocked", "errors": ["scope_not_verified"], "observation": observation}
    if set(observation["paths"]) - set(plan["files"]):
        return {"status": "blocked", "errors": ["uncheckpointed_changes"], "observation": observation}
    context = {"plan_digest": digest(plan), "binding_digest": digest(binding),
               "baseline": baseline, "observation_digest": observation["observation_digest"]}
    snapshot = assets.create_checkpoint(root, plan["files"], checkpoint,
                                        anchor_digest=anchor["digest"], context=context)
    errors = []
    if snapshot["files"] != before["files"]:
        errors.append("assets_changed_during_checkpoint")
    results = _checks(plan, root, "startup", binding) if not errors else {}
    after = _inventory(plan, root)
    if after != before or _binding(plan, root) != binding:
        errors.append("startup_inputs_changed")
    after_observation = _observe(anchor, plan, root, baseline, before["files"])
    if after_observation["observation_digest"] != observation["observation_digest"]:
        errors.append("startup_worktree_changed")
    if not _passed(plan, results, "startup"):
        errors.append("startup_checks_not_passed")
    open_items = unresolved(plan, results, "startup")
    if open_items["blockers"]:
        errors.append("unresolved_startup_dependencies")
    return _seal({"schema": START_SCHEMA, "status": "blocked" if errors else "ready_to_work",
                  "errors": errors, "anchor_digest": anchor["digest"], "plan_digest": digest(plan),
                  "root": str(root), "baseline": baseline, "binding": binding,
                  "initial_files": before["files"], "initial_fingerprint": before["fingerprint"],
                  "observation_digest": observation["observation_digest"],
                  "checkpoint": {"path": str(checkpoint), "manifest_digest": snapshot["manifest_digest"]},
                  "publication": {"pointer": str(pointer), "expected_revision": previous["revision"] if previous else None} if pointer else None,
                  "checks": results, "unresolved": open_items,
                  "limits": "Selected process checks and byte snapshot only; no visual acceptance or authenticated authority."})


def verify_startup(anchor, root, baseline, plan, startup):
    """Allow intended edits, but reject changed requirements/checkers/protected files."""
    anchor = validate(anchor)
    plan = validate_plan(anchor, plan)
    root = root_path(root)
    startup = _receipt(startup, START_SCHEMA)
    errors = []
    if (startup.get("status") != "ready_to_work" or startup.get("anchor_digest") != anchor["digest"]
            or startup.get("plan_digest") != digest(plan) or startup.get("root") != str(root)
            or startup.get("baseline") != baseline):
        errors.append("stale_or_unready_startup")
    if startup.get("binding") != _binding(plan, root):
        errors.append("checker_or_environment_changed")
    if not _passed(plan, startup.get("checks"), "startup"):
        errors.append("startup_checks_not_passed")
    if unresolved(plan, startup.get("checks", {}), "startup")["blockers"]:
        errors.append("unresolved_startup_dependencies")
    checkpoint = startup.get("checkpoint", {})
    manifest = assets.verify_checkpoint(_external(root, checkpoint["path"]), expected_digest=checkpoint["manifest_digest"])
    if (manifest["anchor_digest"] != anchor["digest"] or manifest["files"] != startup.get("initial_files")
            or manifest["context"].get("plan_digest") != digest(plan)
            or manifest["context"].get("baseline") != baseline
            or manifest["context"].get("binding_digest") != digest(startup.get("binding"))
            or manifest["context"].get("observation_digest") != startup.get("observation_digest")
            or digest(manifest["files"]) != startup.get("initial_fingerprint")):
        errors.append("checkpoint_binding_mismatch")
    current = _inventory(plan, root)
    for path in plan["protected_files"]:
        if current["files"].get(path) != startup.get("initial_files", {}).get(path):
            errors.append("protected_file_changed:" + path)
    for path in set(plan["files"]) - set(plan["next_action"]["write_paths"]) - set(plan["protected_files"]):
        if current["files"].get(path) != startup.get("initial_files", {}).get(path):
            errors.append("undeclared_asset_changed:" + path)
    observation = _observe(anchor, plan, root, baseline, startup["initial_files"])
    if observation["status"] != "scope_observed":
        errors.append("scope_not_verified")
    if set(observation["paths"]) - set(plan["files"]):
        errors.append("uncheckpointed_changes")
    return {"status": "blocked" if errors else "startup_current", "errors": errors,
            "files": current["files"], "fingerprint": current["fingerprint"], "observation": observation}


def finish(anchor, root, baseline, plan, startup, review, *, execute=False):
    anchor = validate(anchor)
    plan = validate_plan(anchor, plan)
    root = root_path(root)
    if not execute:
        return {"status": "blocked", "errors": ["explicit_execution_required"]}
    current = verify_startup(anchor, root, baseline, plan, startup)
    if current["status"] == "blocked":
        return current
    checked_review = review_result(anchor, current["observation"], review)
    if checked_review["status"] != "review_ready":
        return {"status": "blocked", "errors": ["independent_review_not_ready"], "review_result": checked_review}
    results = _checks(plan, root, "finish", startup["binding"])
    # A startup check may confirm a known defect (expected nonzero exit). It is
    # never promoted into completion evidence. `both` checks execute again.
    open_items = unresolved(plan, results, "finish")
    errors = []
    after = verify_startup(anchor, root, baseline, plan, startup)
    if after["status"] == "blocked":
        errors.extend(after["errors"])
    if (after["fingerprint"] != current["fingerprint"]
            or after["observation"]["observation_digest"] != current["observation"]["observation_digest"]):
        errors.append("completion_inputs_changed")
    if not _passed(plan, results, "finish"):
        errors.append("completion_checks_not_passed")
    if open_items["blockers"]:
        errors.append("unresolved_completion_dependencies")
    return _seal({"schema": FINISH_SCHEMA,
                  "status": "blocked" if errors else "checks_passed_review_ready", "errors": errors,
                  "anchor_digest": anchor["digest"], "plan_digest": digest(plan),
                  "startup_digest": startup["receipt_digest"], "root": str(root), "baseline": baseline,
                  "binding": _binding(plan, root), "files": current["files"], "fingerprint": current["fingerprint"],
                  "observation_digest": current["observation"]["observation_digest"],
                  "checks": results, "unresolved": open_items, "review": review,
                  "limits": "Configured checks passed and review declarations are current. Reviewer authenticity and visual/customer acceptance are not inferred."})


def verify_finish(anchor, root, baseline, plan, startup, receipt):
    anchor = validate(anchor)
    plan = validate_plan(anchor, plan)
    root = root_path(root)
    receipt = _receipt(receipt, FINISH_SCHEMA)
    current = verify_startup(anchor, root, baseline, plan, startup)
    errors = list(current["errors"])
    if (receipt.get("status") != "checks_passed_review_ready"
            or receipt.get("anchor_digest") != anchor["digest"] or receipt.get("plan_digest") != digest(plan)
            or receipt.get("startup_digest") != startup["receipt_digest"]
            or receipt.get("root") != str(root) or receipt.get("baseline") != baseline
            or receipt.get("fingerprint") != current["fingerprint"] or receipt.get("files") != current["files"]
            or receipt.get("binding") != _binding(plan, root)
            or receipt.get("observation_digest") != current["observation"]["observation_digest"]):
        errors.append("stale_completion")
    review = review_result(anchor, current["observation"], receipt["review"])
    if review["status"] != "review_ready":
        errors.append("independent_review_not_ready")
    if not _passed(plan, receipt.get("checks"), "finish"):
        errors.append("completion_checks_not_passed")
    if unresolved(plan, receipt.get("checks", {}), "finish")["blockers"]:
        errors.append("unresolved_completion_dependencies")
    return {"status": "blocked" if errors else "completion_current", "errors": errors,
            "fingerprint": current["fingerprint"], "observation_digest": current["observation"]["observation_digest"]}


def publish(anchor, root, baseline, plan, startup, receipt, destination):
    """Activate only a current, checked candidate; expected pointer revision is fixed at startup."""
    anchor = validate(anchor)
    plan = validate_plan(anchor, plan)
    root = root_path(root)
    current = verify_finish(anchor, root, baseline, plan, startup, receipt)
    if current["status"] == "blocked":
        return current
    publication = startup.get("publication")
    if not publication:
        raise ValueError("startup did not select a publication pointer")
    pointer = _external(root, publication["pointer"])
    destination = _external(root, destination)
    candidate = assets.create_checkpoint(root, plan["files"], destination, anchor_digest=anchor["digest"],
                                        context={"completion_digest": receipt["receipt_digest"], "plan_digest": digest(plan)})
    if candidate["files"] != receipt["files"]:
        return {"status": "blocked", "errors": ["candidate_changed_during_copy"]}
    current = verify_finish(anchor, root, baseline, plan, startup, receipt)
    if current["status"] == "blocked":
        return current
    active = assets.publish_checkpoint(destination, pointer, expected_revision=publication["expected_revision"],
                                       expected_digest=candidate["manifest_digest"])
    return {"status": "candidate_published", "pointer": str(pointer), "active": active,
            "limits": "An active checkpoint reference was updated; no application or working directory was overwritten."}


def main(argv=None):
    from .context_cli import read_packet
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("show", "start", "resume", "review", "finish", "verify", "publish"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--contract", type=Path, required=True)
        cmd.add_argument("--plan", type=Path, required=True)
        if name != "show":
            cmd.add_argument("--root", type=Path, required=True)
            cmd.add_argument("--baseline", required=True)
        if name == "start":
            cmd.add_argument("--checkpoint", type=Path, required=True)
            cmd.add_argument("--pointer", type=Path)
        if name in ("resume", "review", "finish", "verify", "publish"):
            cmd.add_argument("--startup", type=Path, required=True)
        if name in ("start", "finish"):
            cmd.add_argument("--execute", action="store_true", help="Explicitly run the selected local check commands")
        if name == "finish":
            cmd.add_argument("--review", type=Path, required=True)
        if name in ("verify", "publish"):
            cmd.add_argument("--receipt", type=Path, required=True)
        if name == "publish":
            cmd.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        anchor = validate(read_packet(args.contract))
        plan = validate_plan(anchor, read_packet(args.plan))
        if args.command == "show":
            result = plan_view(anchor, plan)
        elif args.command == "start":
            result = start(anchor, args.root, args.baseline, plan, args.checkpoint, execute=args.execute, pointer=args.pointer)
        elif args.command == "review":
            current = verify_startup(anchor, args.root, args.baseline, plan, read_receipt(args.startup))
            result = current if current["status"] == "blocked" else review_packet(anchor, current["observation"])
        else:
            startup = read_receipt(args.startup)
            if args.command == "resume":
                result = verify_startup(anchor, args.root, args.baseline, plan, startup)
            elif args.command == "finish":
                result = finish(anchor, args.root, args.baseline, plan, startup, read_packet(args.review), execute=args.execute)
            elif args.command == "verify":
                result = verify_finish(anchor, args.root, args.baseline, plan, startup, read_receipt(args.receipt))
            else:
                result = publish(anchor, args.root, args.baseline, plan, startup, read_receipt(args.receipt), args.destination)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
        return int(result.get("status") == "blocked" or result.get("observation", {}).get("status") == "blocked")
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError, RecursionError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

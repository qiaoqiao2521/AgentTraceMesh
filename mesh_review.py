"""Explicit human-reviewed closeout: preview a source-bound change, then apply it.

No model, project command, history refresh, Git write, or automatic acceptance.
Each proposal writes at most one project document OR one new existing-format case.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile

from specmesh.scripts import build_architecture as explorer
from specmesh.specmesh_port.service import SpecMeshService
from specmesh.specmesh_port.snapshot import DocumentSnapshot, MAX_DOCUMENT_BYTES
from history_core.problem_cases import save_case

SCHEMA = "mesh.review.v1"
TARGETS = {"PROJECT.md", "docs/ARCHITECTURE.md", "docs/DECISIONS.md"}
MAX_NOTE = 16000
MAX_PROPOSAL = 1024 * 1024
MAX_REPORT = 128 * 1024 * 1024


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def bounded_file(path, maximum):
    path = Path(path).expanduser().absolute()
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise ValueError("regular_nonsymlink_input_required")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("input_too_large")
    return raw


def load_json(path):
    return json.loads(bounded_file(path, MAX_PROPOSAL))


def validate_text(title, note):
    if (not isinstance(title, str) or not title.strip() or len(title) > 160 or
            any(ord(c) < 32 for c in title)):
        raise ValueError("invalid_review_title")
    if (not isinstance(note, str) or not note.strip() or len(note.encode()) > MAX_NOTE
            or "\x00" in note):
        raise ValueError("invalid_review_note")


def safe_path(value):
    if not isinstance(value, str) or not value or len(value) > 400 or "\\" in value:
        raise ValueError("invalid_relative_evidence")
    p = PurePosixPath(value)
    if (p.is_absolute() or not p.parts or str(p) != value or
            any(s in {".", "..", ".git"} for s in p.parts) or
            any(ord(c) < 32 or c == "\x60" for c in value)):
        raise ValueError("invalid_relative_evidence")
    return value


def reject_symlinks(root, relative):
    p = root / safe_path(relative)
    if any(x.is_symlink() for x in (p, *p.parents) if x != root and x.is_relative_to(root)):
        raise ValueError("review_symlink_rejected")
    return p


def outside_directory(root, path, *, must_exist=False):
    p = Path(path).expanduser().absolute()
    if any(x.is_symlink() for x in (p, *p.parents)):
        raise ValueError("review_symlink_rejected")
    p = p.resolve(strict=must_exist)
    if p.is_relative_to(root) or root.is_relative_to(p):
        raise ValueError("review_output_must_be_outside_project")
    return p


def fresh(root, *, no_model=True):
    # The source identity is the existing Map fingerprint, not a new index.
    architecture = explorer.build_architecture(root, no_model=no_model, run_checks=False)
    source = architecture["source"]
    files = {n["path"]: n["source_sha256"] for n in architecture["map"]["nodes"]
             if n.get("path") and n["id"] == "code://" + n["path"]
             and n.get("authority") == "derived" and n.get("exists")}
    return architecture["project"], {k: source[k] for k in ("revision", "dirty", "source_fingerprint")}, files


def snapshot_evidence(root, files, paths):
    if not isinstance(paths, list) or not 1 <= len(paths) <= 12 or len(set(paths)) != len(paths):
        raise ValueError("one_to_twelve_distinct_evidence_paths_required")
    evidence = []
    with DocumentSnapshot(root) as snapshot:
        for path in paths:
            reject_symlinks(root, path)
            if path not in files:
                raise ValueError("evidence_not_in_current_map: " + path)
            raw = snapshot.read(path)
            if sha(raw) != files[path]:
                raise ValueError("evidence_changed_since_map: " + path)
            text = raw.decode("utf-8")
            evidence.append({"path": path, "sha256": sha(raw), "line_start": 1,
                             "line_end": max(1, len(text.splitlines()))})
        snapshot.verify()
    return evidence


def replay_receipt(root, results_path, source):
    if results_path is None:
        return {"status": "not_provided", "authority": "not_independently_verified"}
    raw = bounded_file(results_path, 2 * 1024 * 1024)
    architecture = explorer.build_architecture(root, results_path=Path(results_path),
                                               run_checks=False)
    if bounded_file(results_path, 2 * 1024 * 1024) != raw:
        raise ValueError("check_receipt_changed_during_replay")
    if any(architecture["source"].get(k) != v for k, v in source.items()):
        raise ValueError("check_receipt_source_changed")
    return {"status": "replayed", "receipt_sha256": sha(raw),
            "binding": architecture["check_binding"],
            "checks": [{k: row.get(k) for k in ("id", "status", "reason", "exit_code", "observed_at")}
                       for row in architecture["checks"]],
            "authority": "caller_supplied_source_bound_receipt_not_independent_acceptance"}


def document_text(old, proposal):
    source = proposal["source"]
    lines = ["", "## " + proposal["title"], "",
             proposal["note"].strip(), "",
             "Review basis: explicit local human review; not an independently verified acceptance result.",
             "Source revision: " + str(source["revision"] or "unversioned") +
             (" (working tree changes present)" if source["dirty"] else ""),
             "Source fingerprint: " + source["source_fingerprint"], "",
             "Evidence:"]
    if proposal["report_checks"]["status"] == "replayed":
        check = proposal["report_checks"]
        lines.extend(["", "Replayed local check receipt (not independent proof): " + check["receipt_sha256"],
                      "Check states: " + ", ".join(str(c["id"]) + "=" + str(c["status"]) for c in check["checks"]), "", "Source evidence:"])
    for row in proposal["evidence"]:
        lines.append("- " + "\x60" + row["path"] + "\x60" + " (SHA-256: " + row["sha256"] + ")")
    return old.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


def document_preview(root, proposal, files):
    target = proposal["target"]
    if target not in TARGETS:
        raise ValueError("unsupported_review_document")
    reject_symlinks(root, target)
    if target not in files:
        raise ValueError("target_not_in_current_map")
    with DocumentSnapshot(root) as snapshot:
        raw = snapshot.read(target)
        if sha(raw) != files[target]:
            raise ValueError("target_changed_since_map")
        new_content = document_text(raw.decode("utf-8"), proposal)
        if len(new_content.encode()) > MAX_DOCUMENT_BYTES:
            raise ValueError("review_document_size_limit")
        snapshot.verify()
    patch = SpecMeshService([root]).propose_update(root, target,
        base_sha256=sha(raw), new_content=new_content)
    return {"base_sha256": patch["base_sha256"], "new_sha256": patch["new_sha256"],
            "patch": patch["patch"]}, new_content


def case_payload(root, project, proposal):
    case_id = "mesh-" + digest({k: proposal[k] for k in
                               ("source", "title", "note", "evidence")})[:24]
    source = proposal["source"]
    # Dirty/unversioned files must not be presented as immutable commit evidence.
    commit = source["revision"] if source["dirty"] is False and source["revision"] else "unknown"
    refs = [{"id": "source-" + str(i+1), "kind": "artifact", "repository": project["id"],
             "path": item["path"], "commit": commit, "line_start": item["line_start"],
             "line_end": item["line_end"], "content_revision": item["sha256"]}
            for i, item in enumerate(proposal["evidence"])]
    return {"id": case_id, "title": proposal["title"], "project": str(root),
            "question": proposal["title"],
            "now": {"judgment": proposal["note"], "task_status": "human-reviewed note; acceptance not independently verified"},
            "reuse": {"unknowns": ["Runtime applicability requires verification on the current task."]},
            "evidence": refs, "mesh_review": {"source": source, "checks": proposal["report_checks"], "authority": "human_authored_candidate"}}


def prepare(root, report, *, title, note, evidence, mode, target=None, case_dir=None, results_path=None):
    root = Path(root).resolve(strict=True)
    validate_text(title, note)
    observed_report = json.loads(bounded_file(report, MAX_REPORT))
    if observed_report.get("schema") != "mesh.project-view.v1":
        raise ValueError("invalid_mesh_report")
    project, source, files = fresh(root)
    if any(observed_report.get("source", {}).get(k) != v for k, v in source.items()):
        raise ValueError("report_source_stale")
    no_model = True
    if observed_report.get("project", {}).get("id") != project["id"]:
        project, source, files = fresh(root, no_model=False)
        no_model = False
        if (observed_report.get("project", {}).get("id") != project["id"] or
                any(observed_report.get("source", {}).get(k) != v for k, v in source.items())):
            raise ValueError("report_project_mismatch")
    proposal = {"schema": SCHEMA, "root_id": sha(str(root).encode()),
                "project": project["id"], "source": source, "mode": mode,
                "title": title.strip(), "note": note,
                "evidence": snapshot_evidence(root, files, evidence),
                "no_model": no_model,
                "report_checks": replay_receipt(root, results_path, source),
                "authorization": "requires_explicit_human_confirmation"}
    if mode == "document":
        if case_dir is not None:
            raise ValueError("document_proposal_does_not_write_case")
        proposal["target"] = target or "docs/DECISIONS.md"
        proposal["preview"], _ = document_preview(root, proposal, files)
    elif mode == "case":
        if not case_dir or target:
            raise ValueError("explicit_case_directory_required")
        directory = outside_directory(root, case_dir)
        if not directory.parent.is_dir() or (directory.exists() and not directory.is_dir()):
            raise ValueError("case_directory_parent_required")
        proposal["case_directory_id"] = sha(str(directory).encode())
        proposal["preview"] = case_payload(root, project, proposal)
    else:
        raise ValueError("invalid_review_mode")
    proposal["confirmation"] = digest(proposal)
    return proposal


def _replace_document(root, target, expected, content):
    # Fixed allowed targets, no symlink traversal. Descriptor-relative writes
    # protect the final directory; optimistic comparison is not a filesystem CAS.
    if target not in TARGETS or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("secure_document_write_unavailable")
    path = reject_symlinks(root, target)
    with DocumentSnapshot(root) as snapshot:
        old = snapshot.read(target)
        if sha(old) != expected:
            raise ValueError("document_changed_before_apply")
        mode = stat.S_IMODE(path.stat().st_mode)
        directory = path.parent
        fd = os.dup(snapshot.fd)
        temporary = None
        try:
            for component in directory.relative_to(root).parts:
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            import secrets
            temporary = ".mesh-review-" + secrets.token_hex(12) + ".tmp"
            stream_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                mode, dir_fd=fd)
            with os.fdopen(stream_fd, "wb") as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(content.encode())
                stream.flush()
                os.fsync(stream.fileno())
            snapshot.verify()
            os.replace(temporary, path.name, src_dir_fd=fd, dst_dir_fd=fd)
            temporary = None
            os.fsync(fd)
        finally:
            try:
                if temporary is not None:
                    try:
                        os.unlink(temporary, dir_fd=fd)
                    except FileNotFoundError:
                        pass
            finally:
                os.close(fd)


def apply(root, proposal, confirmation, *, case_dir=None, results_path=None):
    root = Path(root).resolve(strict=True)
    if not isinstance(proposal, dict):
        raise ValueError("invalid_review_proposal")
    body = {k: v for k, v in proposal.items() if k != "confirmation"}
    if (body.get("schema") != SCHEMA or proposal.get("confirmation") != confirmation
            or digest(body) != confirmation):
        raise ValueError("review_confirmation_mismatch")
    if body.get("root_id") != sha(str(root).encode()):
        raise ValueError("review_root_mismatch")
    validate_text(body["title"], body["note"])
    project, source, files = fresh(root, no_model=body["no_model"])
    if source != body["source"] or project["id"] != body["project"]:
        raise ValueError("review_source_changed")
    if snapshot_evidence(root, files, [row["path"] for row in body["evidence"]]) != body["evidence"]:
        raise ValueError("review_evidence_changed")
    if replay_receipt(root, results_path, source) != body["report_checks"]:
        raise ValueError("review_check_receipt_changed")
    result = {"schema": "mesh.review-receipt.v1", "proposal": confirmation,
              "before_source": source, "acceptance": "not_independently_verified"}
    if body["mode"] == "document":
        if case_dir:
            raise ValueError("document_proposal_does_not_write_case")
        preview, content = document_preview(root, body, files)
        if preview != body["preview"]:
            raise ValueError("review_preview_changed")
        _replace_document(root, body["target"], preview["base_sha256"], content)
        result.update(status="applied", target=body["target"], sha256=preview["new_sha256"])
    elif body["mode"] == "case":
        if not case_dir:
            raise ValueError("explicit_case_directory_required")
        directory = outside_directory(root, case_dir)
        if body["case_directory_id"] != sha(str(directory).encode()):
            raise ValueError("review_case_directory_mismatch")
        case = case_payload(root, project, body)
        if case != body["preview"]:
            raise ValueError("review_preview_changed")
        save_case(directory, case, _expected_revision=None)
        result.update(status="applied", case_id=case["id"])
    else:
        raise ValueError("invalid_review_mode")
    try:
        _, updated, _ = fresh(root, no_model=body["no_model"])
        result.update(reindex_status="source_reobserved", after_source=updated)
    except (OSError, RuntimeError, ValueError):
        # The write already succeeded. Never report rollback or success at reindex.
        result["reindex_status"] = "failed_after_write"
    return result


def write_proposal(root, path, proposal):
    p = outside_directory(root, path)
    if not p.parent.is_dir():
        raise ValueError("proposal_parent_required")
    raw = (json.dumps(proposal, ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > MAX_PROPOSAL:
        raise ValueError("proposal_size_limit")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True, help="generated mesh.json")
    p.add_argument("--title", required=True)
    p.add_argument("--note-file", type=Path, required=True, help="human-authored reviewed Markdown")
    p.add_argument("--evidence", action="append", required=True, help="current source-relative evidence file")
    p.add_argument("--mode", choices=("document", "case"), required=True)
    p.add_argument("--target", choices=sorted(TARGETS))
    p.add_argument("--case-dir", type=Path)
    p.add_argument("--results", type=Path, help="optional source-bound SpecMesh status.json; replay only")
    p.add_argument("--proposal", type=Path, required=True)
    a = sub.add_parser("apply")
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--proposal", type=Path, required=True)
    a.add_argument("--confirm", required=True, help="exact confirmation hash after reviewing preview")
    a.add_argument("--case-dir", type=Path)
    a.add_argument("--results", type=Path, help="same check receipt supplied during prepare")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            note = bounded_file(args.note_file, MAX_NOTE).decode("utf-8")
            result = prepare(args.root, args.report, title=args.title, note=note,
                evidence=args.evidence, mode=args.mode, target=args.target, case_dir=args.case_dir, results_path=args.results)
            write_proposal(args.root.resolve(), args.proposal, result)
            result = {"proposal": str(args.proposal), "confirmation": result["confirmation"],
                      "applied": False, "review": "inspect preview before applying"}
        else:
            result = apply(args.root, load_json(args.proposal), args.confirm, case_dir=args.case_dir, results_path=args.results)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(2, f"Mesh review failed: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

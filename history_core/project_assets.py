"""Bounded project assets derived from existing, read-only Omni indexes.

Recordings and file footprints are historical evidence, not verified delivery.
Never open a project file, refresh a source, or create a separate store.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import hashlib
import json
import ntpath
from pathlib import Path
import posixpath
import re
import sqlite3
import time

from .evidence import redact_text
from .omni import discover_omni_stores, _ro_connect

MAX_STORES = 64
MAX_PROJECTS_PER_STORE = 250
MAX_PROJECTS = 500
MAX_RECORDINGS_PER_STORE = 600
MAX_RECORDINGS = 1200
MAX_FILE_BYTES = 65536
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_FILES = 1500
MAX_REFS = 12
MEMORY_NAMES = {"agents.md", "claude.md", "gemini.md", "project.md", "project_state.md",
                "project_goals.md", "user_directives.md", "decisions.md", "lessons.md",
                "index.md", "architecture.md", "spec.md", "task_plan.md", "findings.md",
                "progress.md"}
ARTIFACT_EXT = {".md", ".markdown", ".txt", ".html", ".pdf", ".docx", ".doc",
                ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".ods", ".odp", ".mp4",
                ".mov", ".webm", ".glb", ".gltf", ".blend", ".png", ".jpg", ".svg"}


def _id(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _display(value):
    return redact_text(str(value or ""))[:1000]


def _num(value):
    return value if type(value) is int and value >= 0 else 0


def _connection(store, deadline):
    conn = _ro_connect(Path(store["db_path"]))
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    return closing(conn)


def _schema(store):
    if store["kind"] == "indexed":
        return "sessions", "cwd", "COALESCE(end_ts_ms,start_ts_ms,0)"
    if store["kind"] == "opencode_family":
        return "session", "directory", "COALESCE(time_updated,time_created,0)"
    return None


def _recording_key(store, sid):
    # Never merge the same ID across accounts or unknown physical origins.
    return (store["source"], store.get("origin_path") or store["store_key"],
            store.get("slot", ""), sid)


def _project_path(project, path):
    """Lexical grouping only; no filesystem operation or symlink resolution."""
    if not isinstance(path, str) or not path or len(path) > 4096 or "\x00" in path or "://" in path:
        return None
    windows = bool(ntpath.splitdrive(project)[0]) or "\\" in project
    mod = ntpath if windows else posixpath
    if not mod.isabs(project):
        return None
    if windows and ntpath.splitdrive(path)[0] and not ntpath.isabs(path):
        return None
    if not windows and (ntpath.splitdrive(path)[0] or "\\" in path):
        return None
    root = mod.normpath(project)
    full = mod.normpath(mod.join(root, path))
    try:
        inside = mod.normcase(mod.commonpath([root, full])) == mod.normcase(root)
    except ValueError:
        inside = False
    if inside:
        rel = mod.relpath(full, root)
        return ("project", rel.replace("\\", "/") if windows else rel) if rel != "." else None
    return "outside", full.replace("\\", "/") if windows else full


def _category(path):
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if (name in MEMORY_NAMES or name.endswith("_archive.md") or
            path.lower().startswith(("plans/", ".specmesh/"))):
        return "memory"
    return "artifact" if posixpath.splitext(name)[1] in ARTIFACT_EXT else "work_file"


def _footprints(project, raw):
    data = json.loads(raw)
    if isinstance(data, list):
        data = {"inferred": data}  # legacy untyped lists cannot attest writes
    if not isinstance(data, dict):
        raise ValueError("invalid_footprint")
    for bucket in ("local", "remote", "inferred"):
        entries = data.get(bucket) or []
        if not isinstance(entries, list):
            raise ValueError("invalid_footprint")
        for entry in entries:
            item = entry if isinstance(entry, dict) else {"path": entry}
            path = item.get("path")
            if not isinstance(path, str) or not path or len(path) > 4096 or "\x00" in path:
                continue
            edits, writes = _num(item.get("edit_count")), _num(item.get("write_count"))
            tool = (bucket == "local" and not item.get("remote") and
                    item.get("source") == "tool" and item.get("confidence") == "high" and edits + writes > 0)
            if bucket == "remote" or item.get("remote"):
                scope, label, signal = "remote", path, "remote_record"
            else:
                resolved = _project_path(project, path)
                if resolved is None:
                    scope, label, signal = "unresolved", path, "inferred"
                else:
                    scope, label = resolved
                    signal = "tool_record" if tool else "inferred"
            yield scope, label, signal, edits if signal == "tool_record" else 0, writes if signal == "tool_record" else 0


def _project_index(stores, coverage, deadline):
    projects, paths, readable = {}, {}, []
    for store in stores[:MAX_STORES]:
        schema = _schema(store)
        if not schema:
            coverage["unsupported_sources"].append(_display(store["label"]))
            continue
        if time.monotonic() > deadline:
            coverage["errors"].append({"store": _display(store["label"]), "reason": "deadline"})
            continue
        table, cwd, ts = schema
        try:
            with _connection(store, deadline) as conn:
                rows = conn.execute(
                    f"SELECT {cwd} AS project,COUNT(*) AS n,MAX({ts}) AS latest FROM {table} "
                    f"WHERE {cwd} IS NOT NULL AND {cwd}<>'' GROUP BY {cwd} "
                    "ORDER BY latest DESC,project LIMIT ?", (MAX_PROJECTS_PER_STORE + 1,)).fetchall()
        except (sqlite3.Error, OSError, ValueError):
            coverage["errors"].append({"store": _display(store["label"]), "reason": "index_unavailable"})
            continue
        readable.append(store)
        coverage["project_list_limited"] |= len(rows) > MAX_PROJECTS_PER_STORE
        for row in rows[:MAX_PROJECTS_PER_STORE]:
            path = row["project"]
            if not isinstance(path, str):
                continue
            pid = _id(path)
            paths[pid] = path
            project = projects.setdefault(pid, {"id": pid, "path": _display(path),
                "name": _display(ntpath.basename(path.rstrip("/\\")) or path),
                "raw_recordings": 0, "latest": 0})
            project["raw_recordings"] += _num(row["n"])
            project["latest"] = max(project["latest"], _num(row["latest"]))
    coverage["readable_stores"] = len(readable)
    ordered = sorted(projects.values(), key=lambda p: (-p["latest"], p["id"]))
    coverage["project_list_limited"] |= len(ordered) > MAX_PROJECTS
    return ordered[:MAX_PROJECTS], paths, readable


def _recordings(stores, project, coverage, deadline):
    records = {}
    for store in stores:
        table, cwd, ts = _schema(store)
        try:
            with _connection(store, deadline) as conn:
                columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                token = "tokens_total" if store["kind"] == "indexed" and "tokens_total" in columns else "NULL"
                has_files = store["kind"] == "indexed" and "files_touched_json" in columns
                rows = conn.execute(
                    f"SELECT id,title,{ts} AS updated,{token} AS tokens FROM {table} WHERE {cwd}=? "
                    "ORDER BY updated DESC,id LIMIT ?", (project, MAX_RECORDINGS_PER_STORE + 1)).fetchall()
        except (sqlite3.Error, OSError, ValueError):
            coverage["errors"].append({"store": _display(store["label"]), "reason": "detail_unavailable"})
            continue
        coverage["recordings_limited"] |= len(rows) > MAX_RECORDINGS_PER_STORE
        for row in rows[:MAX_RECORDINGS_PER_STORE]:
            key = _recording_key(store, str(row["id"]))
            rank = (_num(row["updated"]), not store.get("is_archive", False),
                    has_files, _num(row["tokens"]))
            if key not in records or rank > records[key][0]:
                records[key] = (rank, store, row, has_files)
    ordered = sorted(records.values(), key=lambda x: (-x[0][0], x[1]["store_key"], str(x[2]["id"])))
    coverage["recordings_limited"] |= len(ordered) > MAX_RECORDINGS
    return ordered[:MAX_RECORDINGS]


def _load_footprints(records, coverage, deadline):
    """Only selected metadata rows get their footprint JSON loaded; bound bytes."""
    by_store = defaultdict(list)
    for _, store, row, has_files in records:
        if has_files:
            by_store[store["store_key"]].append((store, str(row["id"])))
        else:
            coverage["file_metadata_missing"] += 1
    budget = MAX_TOTAL_BYTES
    for items in by_store.values():
        store = items[0][0]
        try:
            with _connection(store, deadline) as conn:
                for _, sid in items:
                    if budget <= 0 or time.monotonic() > deadline:
                        coverage["footprints_omitted"] += 1
                        continue
                    row = conn.execute(
                        "SELECT length(CAST(files_touched_json AS BLOB)) AS size,"
                        "CASE WHEN length(CAST(files_touched_json AS BLOB))<=? THEN files_touched_json END AS body "
                        "FROM sessions WHERE id=?", (min(MAX_FILE_BYTES, budget), sid)).fetchone()
                    if row is None or row["size"] is None:
                        coverage["file_metadata_missing"] += 1
                        continue
                    if row["body"] is None:
                        coverage["footprints_omitted"] += 1
                        continue
                    budget -= row["size"]
                    yield store, sid, row["body"]
        except (sqlite3.Error, OSError, ValueError):
            coverage["errors"].append({"store": _display(store["label"]), "reason": "footprints_unavailable"})


def project_assets(*, project_id="", demo=False, data_dir=None, include_archives=False):
    if project_id and not re.fullmatch(r"[0-9a-f]{64}", project_id):
        raise ValueError("invalid_project_id")
    stores = discover_omni_stores(data_dir, demo=demo, include_archives=include_archives)
    deadline = time.monotonic() + 10
    coverage = {"discovered_stores": len(stores), "readable_stores": 0,
                "unsupported_sources": [], "errors": [], "project_list_limited": False,
                "recordings_limited": False, "footprints_omitted": 0,
                "file_metadata_missing": 0, "files_limited": False,
                "store_limit_reached": len(stores) > MAX_STORES}
    projects, paths, readable = _project_index(stores, coverage, deadline)
    result = {"schema_version": "history.project-assets.v1", "demo": demo,
              "coverage": coverage, "projects": projects, "project": None}
    if not project_id:
        return result
    if project_id not in paths or not any(p["id"] == project_id for p in projects):
        raise ValueError("project_asset_not_found")
    project = paths[project_id]
    records = _recordings(readable, project, coverage, deadline)
    agents, files, refs = {}, {}, {}
    known_tokens, total_tokens = 0, 0
    for _, store, row, _ in records:
        key = store["source"] + ":" + store.get("slot", "")
        agent = agents.setdefault(key, {"key": key, "label": _display(store["label"]),
            "recordings": 0, "token_recordings": 0, "tokens": None,
            "tool_files": set(), "inferred_files": set(), "remote_files": set()})
        agent["recordings"] += 1
        tokens = _num(row["tokens"])
        if tokens:
            known_tokens += 1
            total_tokens += tokens
            agent["token_recordings"] += 1
            agent["tokens"] = (agent["tokens"] or 0) + tokens
        refs[(store["store_key"], str(row["id"]))] = {
            "store_key": store["store_key"], "session_id": str(row["id"]),
            "agent": key, "title": _display(row["title"]), "updated": _num(row["updated"])}
    for store, sid, raw in _load_footprints(records, coverage, deadline):
        ref = refs[(store["store_key"], sid)]
        agent = agents[ref["agent"]]
        try:
            footprints = list(_footprints(project, raw))
        except (ValueError, TypeError):
            coverage["footprints_omitted"] += 1
            continue
        seen = set()
        for scope, path, signal, edits, writes in footprints:
            # No remote host identity: isolate unknown hosts by recording.
            identity = (scope, path, store["store_key"], sid) if scope in ("remote", "unresolved") else (scope, path)
            if (identity, signal) in seen:
                continue
            seen.add((identity, signal))
            if identity not in files and len(files) >= MAX_FILES:
                coverage["files_limited"] = True
                continue
            file = files.setdefault(identity, {"id": _id(json.dumps(identity, ensure_ascii=False)),
                "path": _display(path), "scope": scope, "category": _category(path),
                "signals": set(), "agents": {}, "refs": [], "ref_count": 0,
                "recorded_edits": 0, "recorded_writes": 0})
            file["signals"].add(signal)
            file["agents"].setdefault(ref["agent"], set()).add(signal)
            file["recorded_edits"] += edits
            file["recorded_writes"] += writes
            field = {"tool_record":"tool_files", "inferred":"inferred_files", "remote_record":"remote_files"}[signal]
            agent[field].add(identity)
            file["ref_count"] += 1
            if len(file["refs"]) < MAX_REFS:
                file["refs"].append(dict(ref, signal=signal))
    for file in files.values():
        file["signals"] = sorted(file["signals"])
        file["agents"] = [{"key": key, "signals": sorted(s)} for key, s in sorted(file["agents"].items())]
    for agent in agents.values():
        for field in ("tool_files", "inferred_files", "remote_files"):
            agent[field] = len(agent[field])
    result["project"] = {**next(p for p in projects if p["id"] == project_id),
        "recordings": len(records), "token_recordings": known_tokens,
        "tokens": total_tokens if known_tokens else None,
        "agents": sorted(agents.values(), key=lambda a: (-a["recordings"], a["key"])),
        "files": sorted(files.values(), key=lambda f: (f["scope"] != "project", f["category"], f["path"], f["id"])),
        "current_verification": "not_performed"}
    return result

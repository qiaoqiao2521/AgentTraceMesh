"""Explicit local asset snapshots; no host hooks, application execution or history reads.

The caller selects every file and supplies the existing task anchor digest.  A
snapshot is a byte/mode checkpoint, not proof that Blender or another application
can open it.  Restore only creates a new directory.  Publication changes a small
caller-selected pointer, never the working assets.  Cooperating writers use an
exclusive lock; this is not isolation from arbitrary external filesystem writers.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


SCHEMA = "tracemesh.asset-checkpoint.v1"
POINTER_SCHEMA = "tracemesh.asset-pointer.v1"
DEFAULT_MAX_BYTES = 8 * 1024 * 1024 * 1024
MAX_FILES = 4096
MAX_JSON_BYTES = 2 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _sha(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected a SHA-256 digest")
    return value


def _budget(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("invalid byte budget")
    return value


def _paths(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_FILES:
        raise ValueError("select 1..4096 explicit relative files")
    checked = []
    for value in values:
        if (not isinstance(value, str) or len(value) > 4096 or not value
                or any(ord(c) < 32 for c in value) or "\\" in value or ":" in value
                or any(p in ("", ".", "..") or p.casefold() == ".git" for p in value.split("/"))
                or len(value.split("/")) > 128):
            raise ValueError("asset paths must be canonical relative files outside .git")
        checked.append(value)
    if len(set(checked)) != len(checked):
        raise ValueError("duplicate selected asset path")
    ordered = sorted(checked)
    for previous, current in zip(ordered, ordered[1:]):
        if current.startswith(previous + "/"):
            raise ValueError("selected files cannot overlap as ancestors")
    return ordered


def _absolute(value):
    path = Path(value)
    if ".." in path.parts:
        raise ValueError("path traversal is not allowed")
    path = Path(os.path.abspath(path))
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("symlinked paths are not supported")
    return path


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


class _Tree:
    """Descriptor-relative, no-follow reads on an explicitly selected POSIX tree."""
    def __init__(self, root):
        if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            raise ValueError("asset checkpoints require POSIX no-follow file access")
        self.root = _absolute(root)
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(self.fd)
        self.identity = (info.st_dev, info.st_ino)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    def current(self):
        info = self.root.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or (info.st_dev, info.st_ino) != self.identity
                or _absolute(self.root) != self.root):
            raise ValueError("selected directory changed during operation")

    def open(self, relative):
        self.current()
        current = os.dup(self.fd)
        try:
            parts = relative.split("/")
            for i, part in enumerate(parts):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if i < len(parts) - 1:
                    flags |= os.O_DIRECTORY
                child = os.open(part, flags, dir_fd=current)
                os.close(current)
                current = child
            info = os.fstat(current)
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & ~0o777:
                raise ValueError("asset must be a regular file without special permission bits")
            result, current = current, -1
            return result, info
        finally:
            if current >= 0:
                os.close(current)

    def identity_at(self, relative):
        try:
            fd, info = self.open(relative)
        except FileNotFoundError:
            return None
        os.close(fd)
        return _identity(info)


def _stream(tree, relative, remaining, sink=None):
    fd, before = tree.open(relative)
    try:
        if before.st_size > remaining:
            raise ValueError("selected assets exceed byte budget")
        hasher, count = hashlib.sha256(), 0
        while True:
            chunk = os.read(fd, min(CHUNK_BYTES, remaining - count + 1))
            if not chunk:
                break
            count += len(chunk)
            if count > remaining:
                raise ValueError("selected assets exceed byte budget")
            hasher.update(chunk)
            if sink is not None:
                sink.write(chunk)
        after = os.fstat(fd)
        if (_identity(before) != _identity(after) or count != before.st_size
                or tree.identity_at(relative) != _identity(before)):
            raise ValueError("asset changed during operation")
        return {"kind": "file", "mode": stat.S_IMODE(before.st_mode),
                "size": count, "sha256": hasher.hexdigest()}, _identity(before)
    finally:
        os.close(fd)


def _capture(tree, paths, max_bytes, *, allow_missing=False, destination=None):
    files, identities, remaining = {}, {}, _budget(max_bytes)
    for relative in paths:
        try:
            before = tree.identity_at(relative)
            if before is None:
                if not allow_missing:
                    raise FileNotFoundError(relative)
                files[relative], identities[relative] = {"kind": "absent"}, None
                continue
            if destination is None:
                record, identity = _stream(tree, relative, remaining)
            else:
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as output:
                    record, identity = _stream(tree, relative, remaining, output)
                    os.fchmod(output.fileno(), record["mode"])
                    output.flush()
                    os.fsync(output.fileno())
            if identity != before:
                raise ValueError("asset changed before capture")
            files[relative], identities[relative] = record, identity
            remaining -= record["size"]
        except FileNotFoundError:
            # A previously observed file disappearing is not a baseline absence.
            raise
    for relative, identity in identities.items():
        if tree.identity_at(relative) != identity:
            raise ValueError("selected assets changed during capture")
    tree.current()
    return files


def inventory(root, paths, *, max_bytes=DEFAULT_MAX_BYTES, allow_missing=False):
    """Hash explicitly selected files; absence is included only when requested."""
    paths = _paths(paths)
    with _Tree(root) as tree:
        files = _capture(tree, paths, max_bytes, allow_missing=allow_missing)
    return {"files": files, "fingerprint": _digest(files)}


def _context(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("context must be a JSON object of caller-selected version identities")
    encoded = _json_bytes(value)
    if len(encoded) > 32768:
        raise ValueError("checkpoint context exceeds budget")
    return json.loads(encoded)


def _manifest(body):
    if (not isinstance(body, dict)
            or set(body) != {"schema", "anchor_digest", "context", "files", "manifest_digest"}
            or body["schema"] != SCHEMA):
        raise ValueError("invalid asset checkpoint manifest")
    _sha(body["anchor_digest"])
    _context(body["context"])
    if not isinstance(body["files"], dict):
        raise ValueError("invalid asset manifest files")
    _paths(list(body["files"]))
    for record in body["files"].values():
        if record == {"kind": "absent"}:
            continue
        if (not isinstance(record, dict) or set(record) != {"kind", "mode", "size", "sha256"}
                or record["kind"] != "file" or type(record["mode"]) is not int
                or not 0 <= record["mode"] <= 0o777 or type(record["size"]) is not int
                or not 0 <= record["size"] <= 2**63 - 1):
            raise ValueError("invalid asset manifest record")
        _sha(record["sha256"])
    if _sha(body["manifest_digest"]) != _digest({k: v for k, v in body.items() if k != "manifest_digest"}):
        raise ValueError("checkpoint manifest digest mismatch")
    return body


def _read_json(tree, relative):
    output = io.BytesIO()
    _stream(tree, relative, MAX_JSON_BYTES, output)
    return json.loads(output.getvalue())


def _write_json(path, value):
    data = _json_bytes(value) + b"\n"
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("checkpoint metadata exceeds byte budget")
    with path.open("xb") as output:
        output.write(data)
        os.fchmod(output.fileno(), 0o600)
        output.flush()
        os.fsync(output.fileno())


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_tree_directories(path):
    # A file fsync alone does not persist names in newly created subdirectories.
    for directory, _, _ in os.walk(path, topdown=False, followlinks=False):
        _sync_directory(directory)


@contextmanager
def _locked_target(value):
    target = _absolute(value)
    if not target.name or not target.parent.is_dir():
        raise ValueError("select a target with an existing parent directory")
    lock = target.parent / ("." + target.name + ".tracemesh-lock")
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    identity = os.fstat(fd)
    try:
        os.write(fd, str(os.getpid()).encode("ascii"))
        yield target
    finally:
        os.close(fd)
        try:
            current = lock.lstat()
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                lock.unlink()
        except FileNotFoundError:
            pass


def _assert_new(target):
    if target.exists() or target.is_symlink():
        raise FileExistsError("checkpoint and restore destinations must be new")


def _payload_names(root):
    names = set()
    entries = 0
    for parent, directories, filenames in os.walk(root, followlinks=False):
        entries += len(directories) + len(filenames)
        if entries > MAX_FILES * 128:
            raise ValueError("checkpoint directory coverage exceeds budget")
        for name in directories + filenames:
            path = Path(parent) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ValueError("checkpoint contains an unsupported filesystem entry")
        for name in filenames:
            names.add((Path(parent) / name).relative_to(root).as_posix())
        if len(names) > MAX_FILES:
            raise ValueError("checkpoint has too many files")
    return names


def verify_checkpoint(snapshot, *, expected_digest=None, max_bytes=DEFAULT_MAX_BYTES):
    """Verify manifest and all selected payload bytes; does not open an application."""
    snapshot = _absolute(snapshot)
    if expected_digest is not None:
        _sha(expected_digest)
    with _Tree(snapshot) as tree:
        manifest = _manifest(_read_json(tree, "manifest.json"))
        if expected_digest is not None and manifest["manifest_digest"] != expected_digest:
            raise ValueError("wrong or stale checkpoint digest")
        if {p.name for p in snapshot.iterdir()} != {"manifest.json", "files"}:
            raise ValueError("unexpected checkpoint metadata")
        payload = snapshot / "files"
        expected = {name for name, row in manifest["files"].items() if row["kind"] == "file"}
        # Reject a linked payload root before traversing any entries below it.
        with _Tree(payload) as assets:
            if _payload_names(payload) != expected:
                raise ValueError("checkpoint payload coverage mismatch")
            observed = _capture(assets, list(manifest["files"]), max_bytes, allow_missing=True)
            if observed != manifest["files"]:
                raise ValueError("checkpoint payload differs from manifest")
        if _read_json(tree, "manifest.json") != manifest:
            raise ValueError("checkpoint manifest changed during verification")
        tree.current()
    return manifest


def create_checkpoint(root, paths, destination, *, anchor_digest, context=None,
                      max_bytes=DEFAULT_MAX_BYTES, allow_missing=True):
    """Copy explicitly selected baseline bytes to a new, externally located snapshot."""
    _sha(anchor_digest)
    paths = _paths(paths)
    context = _context(context)
    root, destination = _absolute(root), _absolute(destination)
    if destination.is_relative_to(root):
        raise ValueError("checkpoint destination must be outside the asset root")
    with _locked_target(destination) as target:
        _assert_new(target)
        temporary = Path(tempfile.mkdtemp(prefix="." + target.name + ".pending-", dir=target.parent))
        try:
            payload = temporary / "files"
            payload.mkdir(mode=0o700)
            with _Tree(root) as source:
                files = _capture(source, paths, max_bytes, allow_missing=allow_missing, destination=payload)
                body = {"schema": SCHEMA, "anchor_digest": anchor_digest, "context": context, "files": files}
                manifest = {**body, "manifest_digest": _digest(body)}
                _write_json(temporary / "manifest.json", manifest)
                verify_checkpoint(temporary, expected_digest=manifest["manifest_digest"], max_bytes=max_bytes)
                # The root is still the selected root; byte consistency was checked during copy.
                source.current()
            _sync_tree_directories(temporary)
            _assert_new(target)
            os.rename(temporary, target)
            _sync_directory(target.parent)
            return manifest
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)


def restore_checkpoint(snapshot, destination, *, expected_digest, max_bytes=DEFAULT_MAX_BYTES):
    """Restore to a new candidate directory; existing working assets are never replaced."""
    _sha(expected_digest)
    snapshot, destination = _absolute(snapshot), _absolute(destination)
    if destination.is_relative_to(snapshot):
        raise ValueError("restore destination must be outside the checkpoint")
    manifest = verify_checkpoint(snapshot, expected_digest=expected_digest, max_bytes=max_bytes)
    with _locked_target(destination) as target:
        _assert_new(target)
        temporary = Path(tempfile.mkdtemp(prefix="." + target.name + ".pending-", dir=target.parent))
        try:
            with _Tree(snapshot / "files") as source:
                files = _capture(source, list(manifest["files"]), max_bytes,
                                 allow_missing=True, destination=temporary)
            if files != manifest["files"]:
                raise ValueError("checkpoint changed during restore")
            restored = inventory(temporary, list(files), max_bytes=max_bytes, allow_missing=True)
            if restored["files"] != files:
                raise ValueError("restored files differ from checkpoint")
            verify_checkpoint(snapshot, expected_digest=expected_digest, max_bytes=max_bytes)
            _sync_tree_directories(temporary)
            _assert_new(target)
            os.rename(temporary, target)
            _sync_directory(target.parent)
            return {"schema": "tracemesh.asset-restore.v1", "status": "restored",
                    "anchor_digest": manifest["anchor_digest"], "manifest_digest": expected_digest,
                    "destination": str(target), "fingerprint": restored["fingerprint"],
                    "limits": "Selected bytes and modes restored; application health is not checked."}
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)


def _pointer(value):
    if (not isinstance(value, dict)
            or set(value) != {"schema", "snapshot", "manifest_digest", "anchor_digest", "parent_revision", "revision"}
            or value["schema"] != POINTER_SCHEMA or not isinstance(value["snapshot"], str)
            or not Path(value["snapshot"]).is_absolute()):
        raise ValueError("invalid checkpoint publication pointer")
    for key in ("manifest_digest", "anchor_digest", "revision"):
        _sha(value[key])
    if value["parent_revision"] is not None:
        _sha(value["parent_revision"])
    if value["revision"] != _digest({k: v for k, v in value.items() if k != "revision"}):
        raise ValueError("checkpoint pointer digest mismatch")
    return value


def read_pointer(pointer):
    """Read a validated publication revision, or None for an absent pointer.

    The existing parent directory is explicit.  No snapshot is opened and no
    result is accepted merely because a publication pointer exists.
    """
    pointer = _absolute(pointer)
    with _Tree(pointer.parent) as parent:
        try:
            return _pointer(_read_json(parent, pointer.name))
        except FileNotFoundError:
            return None


def publish_checkpoint(snapshot, pointer, *, expected_revision, expected_digest=None,
                       max_bytes=DEFAULT_MAX_BYTES):
    """CAS-update a caller-owned active pointer, never overwrite an asset directory."""
    if expected_revision is not None:
        _sha(expected_revision)
    snapshot, pointer = _absolute(snapshot), _absolute(pointer)
    if pointer.is_relative_to(snapshot):
        raise ValueError("publication pointer must be outside the checkpoint")
    manifest = verify_checkpoint(snapshot, expected_digest=expected_digest, max_bytes=max_bytes)
    with _locked_target(pointer) as target:
        with _Tree(target.parent) as parent:
            try:
                previous = _pointer(_read_json(parent, target.name))
            except FileNotFoundError:
                previous = None
            revision = previous["revision"] if previous is not None else None
            if revision != expected_revision:
                raise ValueError("stale publication revision; another result is already active")
            body = {"schema": POINTER_SCHEMA, "snapshot": str(snapshot),
                    "manifest_digest": manifest["manifest_digest"], "anchor_digest": manifest["anchor_digest"],
                    "parent_revision": revision}
            result = {**body, "revision": _digest(body)}
            fd, name = tempfile.mkstemp(prefix="." + target.name + ".pending-", dir=target.parent)
            temporary = Path(name)
            os.close(fd)
            temporary.unlink()
            try:
                _write_json(temporary, result)
                # Re-check immediately before activation; cooperating publishers hold this lock.
                verify_checkpoint(snapshot, expected_digest=manifest["manifest_digest"], max_bytes=max_bytes)
                try:
                    current = _pointer(_read_json(parent, target.name))
                except FileNotFoundError:
                    current = None
                if current != previous:
                    raise ValueError("publication pointer changed during operation")
                parent.current()
                os.replace(temporary, target)
                _sync_directory(target.parent)
                return result
            finally:
                if temporary.exists():
                    temporary.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--root", required=True, type=Path)
    create.add_argument("--path", dest="paths", action="append", required=True)
    create.add_argument("--destination", required=True, type=Path)
    create.add_argument("--anchor-digest", required=True)
    create.add_argument("--context", type=Path, help="Explicit JSON version-identity object")
    for name in ("verify", "restore", "publish"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--snapshot", required=True, type=Path)
        cmd.add_argument("--expected-digest", required=name == "restore")
        if name == "restore":
            cmd.add_argument("--destination", required=True, type=Path)
        if name == "publish":
            cmd.add_argument("--pointer", required=True, type=Path)
            choice = cmd.add_mutually_exclusive_group(required=True)
            choice.add_argument("--expected-revision")
            choice.add_argument("--initial", action="store_true")
    for cmd in sub.choices.values():
        cmd.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            context = None
            if args.context is not None:
                path = _absolute(args.context)
                with _Tree(path.parent) as tree:
                    context = _read_json(tree, path.name)
            result = create_checkpoint(args.root, args.paths, args.destination,
                                       anchor_digest=args.anchor_digest, context=context, max_bytes=args.max_bytes)
        elif args.command == "verify":
            result = verify_checkpoint(args.snapshot, expected_digest=args.expected_digest, max_bytes=args.max_bytes)
        elif args.command == "restore":
            result = restore_checkpoint(args.snapshot, args.destination,
                                        expected_digest=args.expected_digest, max_bytes=args.max_bytes)
        else:
            result = publish_checkpoint(args.snapshot, args.pointer,
                                        expected_revision=args.expected_revision,
                                        expected_digest=args.expected_digest, max_bytes=args.max_bytes)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

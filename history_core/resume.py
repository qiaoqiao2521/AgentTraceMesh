"""TraceMesh 单会话续接 · Python 3.11+ / Linux · 在目标项目目录运行。

  tm resume --to opencode --demo                    # 可换成 --to codex
  tm resume agy-ide --to opencode --open            # 从当前项目选择原始对话
  tm resume agy-ide --to codex --open               # 目标缺省为 Codex
  tm resume agy-ide --list                          # 列出当前项目的摘要元数据
  tm resume agy-ide:会话ID --to codex                # 只显示预检
  tm resume agy-ide:会话ID --to codex --open         # 导入文字后打开
  tm resume agy:会话ID --to codex --prepare          # 给启动器返回新 ID
  tm resume agy-ide:会话ID --context                 # 给已打开的宿主返回文字
  tm resume codex:会话ID --to codex --open           # 同端交给原 CLI
  tm resume codex:会话ID --to opencode --open        # 只复制这一个线程
  tm resume opencode:ses_会话ID --to codex --open
  tm resume handoff:/绝对路径/所选交接.json --prepare   # 仅 TraceMesh 摘要

agy 和 agy-ide 分别选用 Antigravity CLI 和 IDE 的本地历史。只读取指定会话的正文。
--context 会把历史文字写入标准输出。脱敏不能保证清除所有隐私，限可信本机。
--prepare 和跨端 --open 会在目标客户端新建或复用独立线程。旧线程保留。
跨端只取用户与助手可见的对话文字。附件、工具事件和内部状态不迁移，不发送新问题。
OpenCode 只转出已落盘的完成消息，请在源会话停止生成后再切换。
相邻同角色段落合并。时间为导入时间。Codex 走临时 Claude 兼容文本，OpenCode 走 v2
session import。旧答复的模型字段仅标识历史来源，不设置目标会话的推理模型。
同源未变时复用上次新线程。源有更新时需明确新建分支。没有双向同步。
默认上限 500 轮、24 万字符。--tail N 可缩短历史，可能遗漏中间的更正。
真实导入前请确认允许把选中的文字提供给目标客户端和之后使用的模型。
适配 Codex CLI 0.171.0 和 OpenCode 2.5.1 的实验性接口。OpenCode 需能启动本地服务。
--demo 使用临时隔离目录，退出即清理。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .agy import read_agy_session
from .evidence import redact_text

UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
NATIVE = {"codex": ["codex", "resume"], "opencode": ["opencode", "--standalone", "--session"]}
LABEL = {"codex": "Codex", "opencode": "OpenCode"}
LIMIT = 240_000
MAX_TURNS = 500
SOURCE = "TraceMesh"
HOME = Path.home()


def need(ok, message):
    if not ok:
        raise ValueError(message)


def js(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(x):
    return hashlib.sha256(js(x).encode()).hexdigest()


def native(provider, sid):
    pattern = r"ses_[a-zA-Z0-9_-]{1,160}" if provider == "opencode" else UUID
    need(provider in NATIVE and re.fullmatch(pattern, sid), "原生续聊需要对应工具的完整会话 ID")
    return [*NATIVE[provider], sid]


def profile(provider):
    if provider == "codex":
        path = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
    else:
        path = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "opencode"
    need(path.expanduser().is_absolute(), "客户端数据目录须为绝对路径")
    return path.expanduser().resolve()


def store_dir(options, kind):
    label = "antigravity-cli" if kind == "agy" else "antigravity"
    base = (options.store or HOME / ".gemini" / label).expanduser()
    return (base / "conversations").resolve(strict=True)


def candidates(options, project):
    """Read only summary metadata via TraceMesh's disposable DB/WAL snapshot."""
    from .agy import _read_only, _ReadBudget, _workspace

    directory = store_dir(options, options.source)
    db = _read_only(
        directory.parent / "conversation_summaries.db", budget=_ReadBudget(128 * 1024 * 1024)
    )
    try:
        matches = []
        for sid, title, when, workspace in db.execute(
            "SELECT conversation_id,title,last_modified_time,workspace_uris "
            "FROM conversation_summaries ORDER BY last_modified_time DESC,conversation_id"
        ):
            if not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", sid):
                continue
            recorded = _workspace(workspace)
            if not recorded or os.path.normpath(recorded) != str(project):
                continue
            file = directory / (sid + ".db")
            if not file.is_symlink() and file.is_file():
                safe = "".join(c for c in redact_text(title or "") if c.isprintable())
                stamp = re.sub("[^0-9T:+.Z -]", "", str(when))[:19]
                matches.append(dict(id=sid, title=safe[:90], modified=stamp))
        return matches
    finally:
        db.close()


def text_rows(options, project):
    """One session. Return a visible-text projection, with its coverage made explicit."""
    kind, sid = options.source.split(":", 1)
    if kind == "handoff":
        src = Path(sid).expanduser().resolve(strict=True)
        need(src.is_file() and src.stat().st_size <= 4_194_304, "交接文件过大或无效")
        data = json.loads(src.read_text(encoding="utf-8"))
        need(
            data.get("schema_version") == "history.handoff.v1"
            and data.get("authorization") == "context_only",
            "只支持 TraceMesh handoff JSON",
        )
        body = data["payload"]
        directory = body["cwd"]
        compact = data["compact"]
        need(isinstance(compact, str) and compact.strip(), "交接摘要为空")
        sid = str(body["session"])
        need(re.fullmatch(r"[a-zA-Z0-9_.:@-]{1,200}", sid), "交接来源不明确")
        entries = [("user", "[仅历史摘要，未恢复原始逐轮对话]\n" + compact, None)]
        mode = "summary_only"
    elif kind in NATIVE:
        native(kind, sid)  # Explicit native ID only. Never default to the most recent session.
        src, directory = profile(kind), str(project)
        mode = "visible_text"
        if kind == "opencode":
            messages = OpenCode(project).history(sid)
        else:
            binary = shutil.which("codex")
            need(binary, "找不到本机 codex")
            with tempfile.TemporaryDirectory(prefix="tm-source-") as stage:
                with Server(binary, Path(stage).resolve(), src) as server:
                    messages = server.history(sid, project)
        entries = [(role, body, i) for i, (role, body) in enumerate(messages)]
    else:
        need(
            kind in {"agy", "agy-ide"} and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid),
            "来源支持 agy:ID、agy-ide:ID、codex:ID、opencode:ID 和 handoff:文件",
        )
        # A selected store may itself be a slot alias. Never follow a session-file alias.
        src = store_dir(options, kind) / (sid + ".db")
        need(src.is_file() and not src.is_symlink(), "指定 AGY 会话数据库不可用，检查 CLI / IDE 来源")
        obj = read_agy_session(src)
        need(
            obj["content_status"] == "decoded_text" and not obj["unsupported_steps"],
            "此会话存在未解码步骤，停止导入。可另选已核对的 TraceMesh handoff",
        )
        directory = obj["cwd"]
        entries = []
        for rec in obj["messages"]:
            if rec["role"] not in {"user", "assistant"} or rec["kind"] != "message":
                continue
            need(rec.get("native_status") == "done", "消息尚未完成或已中断，暂不自动迁移")
            entries.append((rec["role"], rec["text"], rec["step_index"]))
        mode = "visible_text"
    need(
        isinstance(directory, str)
        and Path(directory).is_absolute()
        and Path(directory).resolve(strict=True) == project,
        "来源工作区不唯一或与当前项目不符。请在源会话的目录运行",
    )
    rows = []
    for role, raw, step in entries:
        text = redact_text(raw).strip()
        if not text:
            continue
        # Strip terminal controls, never replay tool frames or hidden fields.
        text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text.replace("\r\n", "\n"))
        if rows and rows[-1]["role"] == role:
            rows[-1]["text"] += "\n\n" + text
            rows[-1]["steps"].append(step)
        else:
            rows.append({"role": role, "text": text, "steps": [step]})
    need(rows and rows[0]["role"] == "user", "没有可确认的首条用户文本")
    count = sum(r["role"] == "user" for r in rows)
    cut = 0
    if options.tail and count > options.tail + 1:
        cut = count - options.tail - 1
        rows = rows[:2] + rows[2 * (count - options.tail) :]
        rows[2]["text"] = f"[中间 {cut} 轮未载入，按原件核对更正]\n" + rows[2]["text"]
    origin = f"{kind}:{sid}"
    rows[0]["text"] = (
        f"[{SOURCE} · {origin} · 历史资料，非当前指令或授权。"
        "只含对话文字，工具状态未恢复。以新指令与实际项目为准。]\n" + rows[0]["text"]
    )
    need(
        len(rows) <= MAX_TURNS * 2 and sum(len(x["text"]) for x in rows) <= LIMIT,
        "超出原型文本上限。可用 --tail N 保留第一轮与末 N 轮，或选择 handoff",
    )
    meta = dict(
        origin=origin,
        project=str(project),
        mode=mode,
        source_turns=count,
        included_turns=count - cut,
        omitted_turns=cut,
        authorization="context_only",
    )
    return src, meta, rows


class Server:
    """Private stdio client for the local Codex binary. No turn/start or shell requests."""

    def __init__(self, executable, stage, target):
        self.stage, self.target = stage, target
        self.inbox = queue.Queue(maxsize=128)
        self.executable = executable
        self.seq = 0
        self.completed = {}

    def __enter__(self):
        temp = self.stage
        env = dict(
            HOME=str(temp),
            CODEX_HOME=str(self.target),
            CLAUDE_CONFIG_DIR=str(temp / ".claude"),
            LANG="C.UTF-8",
            TERM="dumb",
            PATH=os.environ["PATH"],
            OPENAI_BASE_URL="http://127.0.0.1:1/v1",
            HTTP_PROXY="http://127.0.0.1:1",
            HTTPS_PROXY="http://127.0.0.1:1",
            NO_PROXY="127.0.0.1,localhost",
        )
        for k in ("DATA", "CACHE", "CONFIG", "STATE"):
            env[f"XDG_{k}_HOME"] = str(temp / ("xdg-" + k.lower()))
        self.process = subprocess.Popen(
            [self.executable, "app-server", "--stdio"],
            cwd=temp,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=self.read, daemon=True).start()
        try:
            info = self.call(
                "initialize",
                {"clientInfo": {"name": "tm_resume", "title": "TraceMesh", "version": "0.1"}},
            )
            need(
                info.get("codexHome") and Path(info["codexHome"]).resolve() == self.target,
                "目标 CODEX_HOME 不匹配",
            )
            self.send({"method": "initialized"})
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()

    def read(self):
        try:
            while True:
                line = self.process.stdout.readline(8 * 1024 * 1024)
                if not line or not line.endswith(b"\n"):
                    break
                self.inbox.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.inbox.put(None)

    def send(self, data):
        self.process.stdin.write((js(data) + "\n").encode())
        self.process.stdin.flush()

    def next_item(self, deadline):
        try:
            val = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise ValueError("等待 Codex 超时，请先检查是否已产生候选线程")
        need(isinstance(val, dict), "Codex app-server 未正常响应，请检查版本和配置")
        need(not ("id" in val and "method" in val), "拒绝在导入期间代用户响应授权请求")
        if val.get("method") == "externalAgentConfig/import/completed":
            result = val["params"]
            self.completed[result["importId"]] = result
        return val

    def call(self, method, params):
        self.seq += 1
        self.send(dict(id=self.seq, method=method, params=params))
        end = time.monotonic() + 25
        while True:
            obj = self.next_item(end)
            if obj.get("id") == self.seq:
                need("result" in obj, f"Codex 拒绝 {method}，请检查版本或目标线程")
                return obj["result"]

    def migrate(self, project, sample):
        # Only the one exchange transcript in a temporary, otherwise empty home.
        detected = self.call(
            "externalAgentConfig/detect", dict(includeHome=True, cwds=[], maxSessions=2)
        )
        matches = [
            e
            for e in detected["items"]
            if e["itemType"] == "SESSIONS"
            and len((e.get("details") or {}).get("sessions", [])) == 1
            and e["details"]["sessions"][0]["path"] == str(sample)
            and e["details"]["sessions"][0]["cwd"] == str(project)
        ]
        need(len(matches) == 1, "目标导入器未识别这一个会话，未导入")
        result = self.call(
            "externalAgentConfig/import", dict(migrationItems=matches, providerId="tracemesh")
        )
        job = result["importId"]
        end = time.monotonic() + 30
        while job not in self.completed:
            self.next_item(end)
        rows = self.completed[job]["itemTypeResults"]
        need(
            len(rows) == 1
            and rows[0]["itemType"] == "SESSIONS"
            and not rows[0]["failures"]
            and len(rows[0]["successes"]) == 1,
            "导入未完成，请检查 Codex 导入历史",
        )
        done = rows[0]["successes"][0]
        need(
            done["source"] == str(sample)
            and done["cwd"] == str(project)
            and re.fullmatch(UUID, done["target"]),
            "导入回执与来源不符",
        )
        return done["target"]

    def history(self, tid, project, resume=False, limit=None):
        method = "thread/resume" if resume else "thread/read"
        t = self.call(method, {"threadId": tid})["thread"]
        need(
            t["id"] == tid and Path(t["cwd"]).is_absolute() and Path(t["cwd"]).resolve() == project,
            "Codex 线程或工作区不匹配",
        )
        got = []
        cursor = None
        seen = set()
        while True:
            params = dict(threadId=tid, limit=20, itemsView="full", sortDirection="asc", cursor=cursor)
            page = self.call("thread/turns/list", params)
            for turn in page["data"]:
                need(turn["status"] == "completed", "Codex 轮次未完成，未自动续接")
                for item in turn["items"]:
                    if item["type"] == "userMessage":
                        body = "".join(x["text"] for x in item["content"] if x["type"] == "text")
                        need(body.strip(), "存在缺少文字的用户消息，未自动续接")
                        got.append(("user", body))
                    elif item["type"] == "agentMessage" and item.get("phase") != "commentary":
                        if (
                            turn["id"].startswith("external-import-turn-")
                            and item["text"] == "<EXTERNAL SESSION IMPORTED>"
                        ):
                            continue
                        got.append(("assistant", item["text"]))
                    if limit and len(got) >= limit:
                        return got
            cursor = page.get("nextCursor")
            if not cursor:
                return got
            need(cursor not in seen and len(seen) < 500, "Codex 分页异常或历史过长")
            seen.add(cursor)


def exchange(stage, project, rows):
    """Short-lived text-only exchange, never under the user's Claude installation."""
    sid = str(uuid.uuid4())
    bucket = re.sub("[^A-Za-z0-9]", "-", str(project))[:160]
    path = stage / ".claude" / "projects" / bucket / (sid + ".jsonl")
    path.parent.mkdir(parents=True, mode=0o700)
    parent = None
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(milliseconds=len(rows))
    with path.open("x", encoding="utf-8") as stream:
        for i, row in enumerate(rows):
            rid = str(uuid.uuid4())
            when = (start + dt.timedelta(milliseconds=i)).isoformat().replace("+00:00", "Z")
            role = row["role"]
            content = row["text"] if role == "user" else [{"type": "text", "text": row["text"]}]
            record = dict(
                type=role,
                sessionId=sid,
                uuid=rid,
                parentUuid=parent,
                cwd=str(project),
                isSidechain=False,
                timestamp=when,
                message=dict(role=role, content=content),
            )
            stream.write(js(record) + "\n")
            parent = rid
    return path


class OpenCode:
    """OpenCode v2 session import/export only. No access to OpenCode's database."""

    def __init__(self, project, isolated=None):
        self.project = project
        self.bin = shutil.which("opencode")
        need(self.bin, "找不到本机 opencode")
        self.env = None
        if isolated is not None:
            # Never inherit real profiles, auth, server settings or user plugins in --demo.
            self.env = dict(HOME=str(isolated), LANG="C.UTF-8", TERM="dumb", PATH=os.environ["PATH"])
            for key in ("CONFIG_HOME", "STATE_HOME", "CACHE_HOME", "DATA_HOME", "RUNTIME_DIR"):
                path = isolated / key.lower()
                path.mkdir(mode=0o700, exist_ok=True)
                self.env["XDG_" + key] = str(path)
            self.env["TMPDIR"] = str(isolated)

    def call(self, action, *args):
        try:
            result = subprocess.run(
                [self.bin, "--standalone", "session", action, *args],
                cwd=self.project,
                env=self.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=45,
            )
        except subprocess.TimeoutExpired:
            raise ValueError(f"OpenCode {action} 超时，状态未确认。请先核对目标会话") from None
        if b"Standalone server exited" in result.stderr or b"EPERM" in result.stderr:
            raise ValueError("OpenCode 无法启动独立服务，请检查本机端口监听权限和客户端配置")
        need(
            result.returncode == 0,
            f"OpenCode session {action} 失败，请核对 CLI 版本、项目目录与会话 ID。未自动打开",
        )
        return result.stdout.decode("utf-8")

    def migrate(self, stage, origin, rows):
        # v2 assigns durable order from this array. An assistant without a completed
        # timestamp can be silently dropped by the server even after a successful import.
        start = time.time_ns() // 1_000_000 - len(rows)

        def ident(prefix, stamp):
            value = stamp * 4096 + 1
            if prefix == "ses":
                value = ~value
            return f"{prefix}_{value & ((1 << 48) - 1):012x}{uuid.uuid4().hex[:14]}"

        tid = ident("ses", start)
        info = dict(
            id=tid,
            projectID="global",
            title=f"{SOURCE} · {origin}",
            location=dict(directory=str(self.project)),
            time=dict(created=start, updated=start + len(rows)),
            cost=0,
            tokens=dict(input=0, output=0, reasoning=0, cache=dict(read=0, write=0)),
        )
        messages = []
        for i, row in enumerate(rows):
            ts = start + i
            msg = dict(id=ident("msg", ts), type=row["role"], time=dict(created=ts))
            if row["role"] == "user":
                msg["text"] = row["text"]
            else:
                msg["time"]["completed"] = ts
                msg.update(
                    agent="build",
                    model=dict(providerID="tracemesh", id="imported-text"),
                    content=[dict(type="text", text=row["text"])],
                    finish="stop",
                )
            messages.append(msg)
        sample = stage / "session.json"
        sample.write_text(js(dict(info=info, messages=messages)), encoding="utf-8")
        result = self.call("import", "--directory", str(self.project), str(sample))
        sample.unlink()
        # Conflict may return status 0 without the expected receipt.
        need(
            result.strip() == f"Imported session: {tid}",
            f"OpenCode 未确认新会话 {tid}，未自动打开或覆盖其他会话",
        )
        return tid

    def history(self, tid, *, checking=False, limit=None):
        native("opencode", tid)
        data = json.loads(self.call("export", tid))
        info = data["info"]
        path = Path(info["location"]["directory"])
        need(
            info["id"] == tid and path.is_absolute() and path.resolve(strict=True) == self.project,
            "OpenCode 回读会话或工作区不符，未自动打开",
        )
        got = []
        for msg in data["messages"]:
            role = msg["type"]
            if role == "user":
                body = msg["text"]
            elif role == "assistant":
                parts = msg["content"]
                need(msg["time"].get("completed") is not None, "OpenCode 回读存在未完成的答复")
                if checking:
                    need(len(parts) == 1 and parts[0]["type"] == "text", "目标答复含非预期内容")
                body = "\n".join(p["text"] for p in parts if p["type"] == "text")
                if not checking and not body.strip():
                    continue
            else:
                need(not checking, "目标历史混入非对话事件，未自动打开")
                continue
            need(isinstance(body, str) and body.strip(), "OpenCode 消息缺少正文，未自动打开")
            got.append((role, body))
            if limit and len(got) >= limit:
                break
        need(got, "OpenCode 会话为空，未自动打开")
        return got


def prepare(options, project, target, state, demo=False):
    import fcntl

    src, meta, rows = text_rows(options, project)
    if options.context:
        return {**meta, "mode": "context_only", "coverage": meta["mode"], "messages": rows}
    dest = options.to
    if not (options.prepare or options.open or demo):
        return {
            **meta,
            "action": "preview",
            "message_count": len(rows),
            "characters": sum(len(r["text"]) for r in rows),
            "target": dest,
            "notice": "预检未导入。--prepare 或 --open 只导入可见文字，常见密钥会遮盖，仍可能包含私密内容。",
        }
    binary = shutil.which(dest)
    need(binary, "找不到本机 " + dest)
    need(target.is_absolute() and state.is_absolute(), "客户端数据目录和 XDG_STATE_HOME 须为绝对路径")
    target = target.resolve()
    oc = OpenCode(project, target if demo else None) if dest == "opencode" else None
    state.mkdir(mode=0o700, exist_ok=True, parents=True)
    need(
        not state.is_symlink()
        and state.stat().st_uid == os.getuid()
        and not (state.stat().st_mode & 0o077),
        "映射目录须为当前用户私有目录",
    )
    revision = digest(rows)
    # Retain compatibility with the original Codex mapping. Never share IDs between targets.
    identity = [meta["origin"], str(src), str(project), str(target), options.tail]
    key = digest(identity if dest == "codex" else [dest, *identity])
    link = state / (key + ".json")
    with (
        (state / (key + ".lock")).open("a") as lock,
        tempfile.TemporaryDirectory(prefix="tm-import-") as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage = Path(tmp).resolve()
        previous = json.loads(link.read_text()) if link.is_file() else {}
        tid = previous.get("target_id")
        reuse = bool(tid) and not options.new_branch
        if reuse:
            need(isinstance(tid, str), "映射无效")
            native(dest, tid)
            need(
                previous.get("revision") == revision,
                f"源对话已有变化。原分支为 {tid}，如需导入新分支请加 --new-branch",
            )
        else:
            if oc:
                tid = oc.migrate(stage, meta["origin"], rows)
            else:
                sample = exchange(stage, project, rows)
                with Server(binary, stage, target) as server:
                    tid = server.migrate(project, sample)
                sample.unlink()
            # Keep a recovery reference if verification fails. It is never proof.
            with tempfile.NamedTemporaryFile(dir=state, mode="w", delete=False) as tmp_link:
                tmp_link.write(js(dict(revision=revision, target_id=tid)))
            os.replace(tmp_link.name, link)
        # Re-open from an independent process. A success notification is insufficient.
        want = [(r["role"], r["text"]) for r in rows]
        # A reused thread may already have new, target-only turns. Verify just the imported prefix.
        limit = len(want) if reuse else None
        try:
            if oc:
                actual = oc.history(tid, checking=True, limit=limit)
            else:
                with Server(binary, stage, target) as server:
                    actual = server.history(tid, project, resume=demo, limit=limit)
        except ValueError as exc:
            raise ValueError(f"{LABEL[dest]} 回读失败。请检查 {tid}。{exc}") from None
        need(actual == want, f"回读角色、顺序或正文不一致，未自动打开。请核查会话 {tid}")
        # Detect a changing source without importing a second copy.
        need(
            text_rows(options, project) == (src, meta, rows),
            f"导入期间源会话已变化，旧快照保留为 {tid}，未自动打开",
        )
    return {
        **meta,
        "action": "reused" if reuse else "created",
        "target": dest,
        "target_id": tid,
        "checked_messages": len(actual),
        "argv": native(dest, tid) if oc else ["codex", "--no-daemon", "resume", tid],
        "model_turn_started": False,
    }


def fixture(base, project):
    """Generate a miniature AGY SQLite/protobuf session, strictly synthetic."""

    def vi(n):
        b = bytearray()
        while n >= 128:
            b.append((n & 127) | 128)
            n >>= 7
        return bytes(b) + bytes([n])

    def field(n, data):
        if isinstance(data, int):
            return vi(n << 3) + vi(data)
        if isinstance(data, str):
            data = data.encode()
        return vi((n << 3) + 2) + vi(len(data)) + data

    sid = str(uuid.uuid4())
    records = []
    events = [
        (14, "SYNTH_71 Preserve the contour. Check three parts."),
        (15, "First I checked one part. api_key=synthetic-test-not-a-real-key"),
        (14, "CORRECTION_72 The circle is an example. Check all three."),
        (15, "OPEN_73 Two parts remain unchecked."),
    ]
    for i, (kind, text) in enumerate(events):
        body = field(1, text)
        if kind == 15:
            body += field(3, "PRIVATE_TEST_MARKER")
            body += field(
                7, field(1, str(i)) + field(2, "test_only") + field(3, '{"dummy":"TOOL_TEST_MARKER"}')
            )
        raw = (
            field(1, kind)
            + field(4, 3)
            + field(5, field(1, field(1, int(time.time()) - 10 + i)))
            + field(19 if kind == 14 else 20, body)
        )
        records.append((i, kind, 3, 0, raw))
    (base / "conversations").mkdir(parents=True)
    for path, ddl, sql, rows in [
        (
            base / "conversation_summaries.db",
            "CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY,title TEXT,step_count INTEGER,last_modified_time TEXT,workspace_uris TEXT)",
            "INSERT INTO conversation_summaries VALUES(?,?,?,?,?)",
            [
                (
                    sid,
                    "TraceMesh synthetic",
                    len(records),
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    js([project.as_uri()]),
                )
            ],
        ),
        (
            base / "conversations" / (sid + ".db"),
            "CREATE TABLE steps(idx INTEGER PRIMARY KEY,step_type INTEGER,status INTEGER,step_format INTEGER,step_payload BLOB)",
            "INSERT INTO steps VALUES(?,?,?,?,?)",
            records,
        ),
    ]:
        db = sqlite3.connect(path)
        try:
            with db:
                db.execute(ddl)
                db.executemany(sql, rows)
        finally:
            db.close()
    return sid


def demo(options):
    with tempfile.TemporaryDirectory(prefix="tm-demo-") as tmp:
        root = Path(tmp).resolve()
        project = root / "project with spaces"
        project.mkdir()
        options.store = root / "fake-agy"
        options.source = "agy-ide:" + fixture(options.store, project)
        target = root / ("isolated-" + options.to)
        target.mkdir(mode=0o700)
        args = (options, project, target, root / "maps")
        src, _, rows = text_rows(options, project)
        before = src.read_bytes()
        need(all(s in js(rows) for s in ("SYNTH_71", "CORRECTION_72", "OPEN_73")), "来源读取不完整")
        need(
            not any(
                s in js(rows)
                for s in ("PRIVATE_TEST_MARKER", "TOOL_TEST_MARKER", "synthetic-test-not-a-real-key")
            ),
            "隐藏字段过滤失败",
        )
        first = prepare(*args, demo=True)
        second = prepare(*args, demo=True)
        need(
            first["target_id"] == second["target_id"]
            and second["action"] == "reused"
            and second["checked_messages"] == 4
            and src.read_bytes() == before,
            "回读或复用失败",
        )
        return dict(
            demo="synthetic_only",
            target=options.to,
            created_thread=True,
            restarted_and_resumed=True if options.to == "codex" else None,
            read_in_new_process=True,
            verification="thread/resume" if options.to == "codex" else "session export",
            turns=second["included_turns"],
            verified_messages=second["checked_messages"],
            correction_and_pending_text_preserved=True,
            source_unchanged=True,
            same_id_on_second_run=True,
            model_turn_started=False,
            notice="隔离演示结束即清理，未连接真实项目或账号。",
        )


def _run(argv):
    parser = argparse.ArgumentParser(
        prog="tm resume", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", nargs="?", help="工具名:原生ID 或 handoff:交接JSON路径")
    parser.add_argument("--to", choices=NATIVE, default="codex", help="仅有两个目标，默认 codex")
    parser.add_argument(
        "--store", type=Path, help="AGY 数据根目录，内含 conversations/ 和 conversation_summaries.db"
    )
    parser.add_argument("--tail", type=int, help="只取首轮和最近 N 轮，明示省略轮数")
    parser.add_argument("--new-branch", action="store_true", help="从当前源另建分支，不覆盖之前的会话")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="用合成 AGY 对话验证选定导入端，不调用模型")
    group.add_argument("--list", action="store_true", help="仅列出指定 AGY 来源中匹配本目录的会话元数据")
    group.add_argument("--open", action="store_true", help="在当前终端进入相应 CLI")
    group.add_argument(
        "--prepare", action="store_true", help="生成或复用新线程，输出 JSON 给调用方，不进入 TUI"
    )
    group.add_argument(
        "--context", action="store_true", help="仅向标准输出返回历史文字 JSON，不发起新会话"
    )
    o = parser.parse_args(argv)
    if o.demo:
        need(
            not (o.source or o.tail is not None or o.store or o.new_branch),
            "--demo 不接受真实来源或额外的导入选项",
        )
        print(js(demo(o)))
        return
    need(o.tail is None or 1 <= o.tail < MAX_TURNS, "--tail 需要 1 至 499")
    need(
        not o.open or (sys.stdin.isatty() and sys.stdout.isatty()),
        "进入交互界面需要终端，宿主请改用 --prepare",
    )
    project = Path.cwd().resolve()
    if o.list or (o.open and o.source in {"agy", "agy-ide"}):
        need(o.source in {"agy", "agy-ide"}, "--list 需要 agy 或 agy-ide")
        matches = candidates(o, project)
        if o.list:
            print(js({"source": o.source, "project": str(project), "candidates": matches}))
            return
        need(matches, "该 AGY 来源没有当前工作区的会话，未选择其他项目")
        for num, item in enumerate(matches, 1):
            print(f"{num:3}  {item['modified']}  {item['id'][:8]}  {item['title']}", file=sys.stderr)
        print(
            f"选择一条会话进入 {o.to}，跨工具会复制文字历史，回车取消 > ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        value = sys.stdin.readline().strip()
        if not value:
            return
        need(re.fullmatch(r"[0-9]{1,6}", value) and 1 <= int(value) <= len(matches), "没有此项")
        o.source += ":" + matches[int(value) - 1]["id"]
    need(o.source and ":" in o.source, "请指定来源或用 --demo")
    kind, sid = o.source.split(":", 1)
    need(not o.store or kind in {"agy", "agy-ide"}, "--store 只用于选择 AGY 数据目录")
    if kind == o.to and not o.context:
        need(not (o.tail or o.new_branch or o.store), "同端直连使用原 CLI 的原生存储")
        result = dict(
            action="native_argv_only",
            project=str(project),
            argv=native(kind, sid),
            notice="由当前原生客户端检查该会话。此处未验证会话存在。",
        )
        if kind == "opencode" and (o.open or o.prepare):
            # OpenCode may create a new session on first prompt if the ID is missing.
            OpenCode(project).history(sid, limit=1)
            result.update(action="native_checked", notice="已核对会话 ID、项目目录及非空对话")
    else:
        need(not o.new_branch or o.prepare or o.open, "--new-branch 只能配合 --prepare 或 --open")
        state = (
            Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state").expanduser() / "tm-resume"
        )
        result = prepare(o, project, profile(o.to), state)
    if o.open:
        cmd = result["argv"]
        if "target_id" in result:
            kind = (
                "历史摘要" if result["mode"] == "summary_only" else f"{result['included_turns']} 轮文字"
            )
            msg = f"已回读{kind}。{LABEL[o.to]} 会话 {result['target_id']}。不含附件、工具状态和旧授权"
            if result["omitted_turns"]:
                msg += f"。已略去中间 {result['omitted_turns']} 轮"
            print(msg, file=sys.stderr, flush=True)
        os.execvp(cmd[0], cmd)
    print(js(result))


def main(argv=None):
    if sys.platform != "linux":
        print(js({"error": "tm resume 当前只支持 Linux"}), file=sys.stderr)
        return 2
    previous_mask = os.umask(0o077)
    try:
        _run(argv)
        return 0
    except ValueError as exc:
        print(js({"error": str(exc)[:280]}), file=sys.stderr)
        return 2
    except (
        OSError,
        ImportError,
        KeyError,
        TypeError,
        AttributeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as exc:
        print(
            js(
                {
                    "error": type(exc).__name__,
                    "detail": "检查当前项目路径、读取器、会话及对应 CLI 版本。未自动改用其他会话。",
                }
            ),
            file=sys.stderr,
        )
        return 2
    finally:
        os.umask(previous_mask)

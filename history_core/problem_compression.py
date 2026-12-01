"""Evidence-linked problem drafts from bounded public conversation windows.

The caller pins the index revision/read view. This module neither opens raw
recordings nor calls a model, executes history, or decides that a task is done.
User-message boundaries and wording are retrieval hints, not semantic verdicts.
"""
from __future__ import annotations

import hashlib
import json
import re

from .compact_search import NATIVE_PUBLIC_SOURCES, read_native_page
from .evidence import _redact, redact_indexed_window, redact_text
from .indexed_materials import _source_capture
from .message_ordinals import ordered_message_ids_sql
from .messages import BODY_PAGE_CHARS, METADATA_CHARS, _display_metadata, _object
from .markers import MARKER_SOURCES, marker_rows
from .projection import PLACEHOLDER
from .providers import uses_message_index
from .reuse import query_budget
from .sources import _indexed_public_message_sql


SCHEMA_VERSION = "history.problem-compression.v1"
MAX_MESSAGES = 100
# Generic excerpts stay short; human wording and substantive conclusions are the
# evidence a case exists for, so they keep their decisive middle instead of being
# cut into a half sentence.
EXCERPT_CHARS = 360
HUMAN_EXCERPT_CHARS = 3000
CONCLUSION_EXCERPT_CHARS = 2500
_NEW_REQUEST = re.compile(r"^(?:另外|另一个|新问题|还有一个|第二个|next question\b|another (?:question|task)\b|separately\b)", re.I)
_FOLLOWUP = re.compile(r"^(?:不对|不是|不行|还是|仍然|刚才|之前|其实|改成|应该|你(?:没有|没|又|理解)|继续|接着|再试|按这个|就这个|对[，。！!\s]|好[，。！!\s]|可以[，。！!\s]|continue\b|proceed\b|actually\b|instead\b|still\b|no[,!\s]|yes[,!\s])", re.I)
_FRICTION = re.compile(r"不对|不行|卡住|报错|失败|没用|未解决|反复|重复|\b(?:failed|failure|error|stuck|retry|broken)\b", re.I)
_STOP = re.compile(r"^(?:(?:先|现在|请)\s*)?(?:停止|暂停|取消|别再|不要继续|等一下)|^(?:stop|pause|cancel|hold on|wait)\b", re.I)
_WAIT = re.compile(r"等待(?:你|用户|权限|批准|输入|确认)|需要(?:你|用户).{0,12}(?:提供|确认|授权)|\b(?:waiting for|awaiting)\b", re.I)
_COMPLETION = re.compile(r"已(?:经)?完成|完成了|改好了|修好了|测试通过|全部通过|\b(?:done|fixed|completed|tests? passed)\b", re.I)
_SOLUTION = re.compile(r"解决|原因|修复|改用|换成|方案|```|\b(?:solution|because|fix|workaround|instead)\b", re.I)

# Host or tool text injected into the user role. It is not human wording, so it
# must not open a problem segment or become a requirement.
_SHELL_MARKERS = (
    ("total_tokens", re.compile(r"^\s*<total_tokens>")),
    ("environment", re.compile(r"^\s*#\s*Environment\b")),
    ("todo_reminder", re.compile(r"^\s*The TodoWrite tool hasn't been used")),
    ("files_mentioned", re.compile(r"^\s*#\s*Files mentioned by the user:")),
    ("task_notification", re.compile(r"^\s*<task-notification>")),
    ("model_banner", re.compile(r"^\s*You are powered by the model named\b")),
    ("agent_types", re.compile(r"^\s*Available agent types for the Agent tool:")),
    ("skill_list", re.compile(r"^\s*The following skills are available for use with the Skill tool:")),
    ("codebase_instructions", re.compile(r"^\s*Codebase and user instructions are shown below\.")),
    ("context_preamble", re.compile(r"^\s*As you answer the user's questions, you can use the following context:")),
    ("date_line", re.compile(r"^\s*Today's date is\s*\d{4}-\d{2}-\d{2}\.?\s*$")),
)
# An answer relayed through a question envelope is human wording, not a new ask.
_REPLY_ENVELOPE = re.compile(r"^\s*<send_user_message_question_reply>")
# A command that changes state is worth retaining; a plain probe is not.
_STATE_CHANGE = re.compile(
    r"(?:\bgit\s+(?:add|commit|checkout|reset|merge|rebase|push|pull|stash|clone)\b|\bmv\b|\bcp\b|"
    r"\brm\b|\bmkdir\b|\brmdir\b|\btouch\b|\bchmod\b|\bchown\b|\bln\b|\btar\b|\bunzip\b|"
    r"\bsed\s+-i\b|\bpatch\b|\bapply\b|\bsave\b|\bwrite\b|\bedit\b|\bblender\b|\bbpy\b|"
    r"\bpip\b|\bnpm\b|\bapt\b|\bsystemctl\b|\bdocker\b|\bpytest\b|\bmake\b|\bcmake\b|"
    r"\bcargo\b|\bpython3?\b|\bnode\b|\bexport\b|\binstall\b)", re.I)
_ERROR_HINT = re.compile(
    r"traceback|exit code: [1-9]|errcode|errno|segmentation fault|not found|no such file|"
    r"permission denied|timed out|\berror\b|\bexception\b", re.I)


def _shell_kind(text):
    """Name an injected envelope, or return None for human wording."""
    value = str(text or "")
    for name, pattern in _SHELL_MARKERS:
        if pattern.match(value):
            return name
    return None


def _human_message(item):
    return (item.get("role") == "user" and item.get("kind") not in ("tool_use", "tool_result")
            and not item.get("system_shell"))


def _excerpt_limit(item, *, conclusion=False):
    if _human_message(item):
        return HUMAN_EXCERPT_CHARS
    return CONCLUSION_EXCERPT_CHARS if conclusion else EXCERPT_CHARS


# Read-only lookups the agent runs to orient itself.
_PROBE_TOOLS = frozenset({"read", "read_file", "view", "glob", "grep", "ls", "list", "listdir",
                          "search", "codesearch", "webfetch", "websearch", "tree", "stat",
                          "todo", "todowrite", "update_plan", "write_stdin", "wait"})


def _attempt_retention(attempt):
    """Choose which side of a tool pair carries signal, or none.

    A failed attempt keeps its command and its error output; a state-changing
    command keeps the command, not the dump it printed; a plain probe keeps
    nothing.
    """
    if attempt["status"] == "error":
        return "both"
    if (attempt.get("tool") or "").strip().lower() in _PROBE_TOOLS:
        return None
    if _STATE_CHANGE.search(attempt.get("input_excerpt") or ""):
        return "call"
    if _ERROR_HINT.search(" ".join(attempt.get("result_excerpts") or [])):
        return "result"
    return None


def _short(text, limit=EXCERPT_CHARS):
    clean = str(text or "")
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


def _visible_summary(value):
    """Keep compact structured result facts; detailed tool text has a locator."""
    result = {}
    for key in ("name", "category", "headline", "file_path", "change_kind", "exit_status", "exit_code", "is_error"):
        item = value.get(key)
        if isinstance(item, str):
            result[key] = _short(item, 160)
        elif item is None or type(item) in (bool, int):
            result[key] = item
    return result


def _signal(kind, message, pattern, *, basis="wording", limit=EXCERPT_CHARS):
    """Quote the actual match in the already-masked window, with source offsets."""
    text = message["text"]
    match = pattern.search(text)
    start = max(0, match.start() - 120) if match else 0
    excerpt = text[start:start + limit]
    return {"kind": kind, "basis": basis, "actor": message["role"],
            "text": excerpt, "text_offset": start,
            "text_offset_basis": message["text_offset_basis"],
            "evidence": [f"m{message['message_index']}"]}


def _capture_metadata(raw):
    """Keep projection loss separate from the physical captured-prefix status."""
    result = _source_capture(raw)
    value = _object(raw).get("source_capture")
    if not isinstance(value, dict):
        return result
    for key in ("projection_version", "image_fields", "lossy_fields", "omitted_bytes",
                "omitted_lines", "skipped_lines", "complete_lines"):
        if type(value.get(key)) is int and value[key] >= 0:
            result[key] = value[key]
    for key in ("capture_mode", "index_coverage", "audit_coverage"):
        if isinstance(value.get(key), str) and len(value[key]) <= 128:
            result[key] = redact_text(value[key])
    return result


def _trace_marker_payload(value):
    """Keep only redacted, source-located marker fields; never export trace context."""
    if not isinstance(value, dict):
        return None
    kind, event = value.get("kind"), value.get("event")
    if kind not in ("skill", "output_style") or not isinstance(event, str) or not event:
        return None
    result = {"kind": kind, "event": redact_text(event)[:64]}
    for field, limit in (("name", 128), ("path", 512), ("version", 128),
                         ("evidence_origin", 128), ("hook_event", 64),
                         ("tool_name", 128), ("request_status", 64),
                         ("repository", 128), ("git_revision", 64), ("blob_sha", 64),
                         ("rule_identity_basis", 64), ("rule_identity_status", 64)):
        item = value.get(field)
        if isinstance(item, str):
            safe = redact_text(item)
            result[field] = safe[:limit]
            if value.get(field + "_truncated") is True or len(safe) > limit:
                result[field + "_truncated"] = True
    content_hash = value.get("content_hash")
    if isinstance(content_hash, str) and re.fullmatch(r"[0-9a-fA-F]{64}", content_hash):
        result["content_hash"] = content_hash.lower()
    raw_ref = value.get("raw_ref")
    if isinstance(raw_ref, dict):
        safe_ref = {}
        line_no = raw_ref.get("line_no")
        if type(line_no) is int and line_no > 0:
            safe_ref["line_no"] = line_no
        for field in ("record_id", "parent_message_id", "json_pointer"):
            item = raw_ref.get(field)
            if isinstance(item, str):
                safe_ref[field] = redact_text(item)[:512]
        if safe_ref:
            result["raw_ref"] = safe_ref
    marker_index = value.get("marker_index")
    if type(marker_index) is int and marker_index >= 0:
        result["marker_index"] = marker_index
    if value.get("metadata_truncated") is True:
        result["metadata_truncated"] = True
    truncated_fields = value.get("truncated_fields")
    if isinstance(truncated_fields, list):
        result["truncated_fields"] = [redact_text(item)[:64] for item in truncated_fields
                                      if isinstance(item, str)][:16]
    return result


def _indexed_page(indexer, session_id, start, limit):
    """Number lightweight keys first, then redact only selected public bodies."""
    with query_budget(indexer) as conn:
        session = conn.execute("SELECT SUBSTR(cwd,1,4096) AS cwd, "
                               "SUBSTR(activity_metadata_json,1,?) AS metadata "
                               "FROM sessions WHERE id=?", (METADATA_CHARS, session_id)).fetchone()
        if session is None:
            raise ValueError("session_not_found")
        ordered, args = ordered_message_ids_sql(conn, session_id)
        selected = conn.execute(f"""WITH ordered AS ({ordered})
            SELECT m.id,o.message_index FROM ordered o JOIN messages m ON m.id=o.id
            WHERE m.session_id=? AND o.message_index>=? AND {_indexed_public_message_sql('m')}
            ORDER BY o.message_index LIMIT ?""", [*args, session_id, start, limit + 1]).fetchall()
        more, selected = len(selected) > limit, selected[:limit]
        positions = {row["id"]: row["message_index"] for row in selected}
        messages = []
        marker_coverage = {
            "source": indexer.source,
            "status": "recorded_markers_only" if indexer.source in MARKER_SOURCES else "not_instrumented",
            "observed_in_window": 0,
            "absence_is_not_proof": True,
            "effect_assessment": "not_performed",
        }
        if selected:
            conn.create_function("hv_compress_chars", 1, lambda value: len(value or ""), deterministic=True)
            conn.create_function("hv_compress_window", 3, redact_indexed_window, deterministic=True)
            conn.create_function("hv_compress_metadata", 1, _display_metadata, deterministic=True)
            placeholders = ",".join("?" for _ in selected)
            rows = conn.execute(f"""SELECT m.id,m.role,m.kind,m.ts_ms,
                hv_compress_chars(m.text) AS char_count,
                hv_compress_window(m.text,0,?) AS text,
                SUBSTR(m.tool_summary_json,1,?) AS tool_summary_json,
                hv_compress_chars(m.tool_summary_json)>? AS tool_summary_truncated,
                hv_compress_metadata(m.activity_meta_json) AS metadata
                FROM messages m WHERE m.session_id=? AND m.id IN ({placeholders})
                AND {_indexed_public_message_sql('m')}""",
                [BODY_PAGE_CHARS, METADATA_CHARS, METADATA_CHARS, session_id, *positions]).fetchall()
            for row in rows:
                meta = _object(row["metadata"])
                size = row["char_count"]
                messages.append({
                    "message_index": positions[row["id"]], "role": row["role"], "kind": row["kind"],
                    "ts_ms": row["ts_ms"], "text": row["text"], "char_count": size,
                    "text_offset": 0, "text_offset_basis": "indexed_text",
                    "next_text_offset": BODY_PAGE_CHARS if size > BODY_PAGE_CHARS else None,
                    "truncated": size > BODY_PAGE_CHARS,
                    "call_id": meta.get("tool_call_id"),
                    "call_id_truncated": bool(meta.get("call_id_truncated")),
                    "tool_summary": _redact(_object(row["tool_summary_json"])),
                    "tool_summary_truncated": bool(row["tool_summary_truncated"]),
                })
            if indexer.source in MARKER_SOURCES and messages:
                by_index = {item["message_index"]: item for item in messages}
                for marker in marker_rows(
                    conn, indexer.source, session_id=session_id,
                    message_ids=(list(positions) if indexer.source != "antigravity"
                                 else list(positions.values())),
                ):
                    message = by_index.get(marker.get("message_index"))
                    if message is None:
                        continue
                    safe_marker = _trace_marker_payload(marker)
                    if safe_marker is not None:
                        message.setdefault("trace_markers", []).append(safe_marker)
                        marker_coverage["observed_in_window"] += 1
    messages.sort(key=lambda item: item["message_index"])
    provider = getattr(indexer, "_coverage", {}).get(session_id, {})
    coverage = {"content_status": provider.get("content_status", "unknown"),
                "unsupported_steps_count": len(provider.get("unsupported_steps") or [])}
    errors = []
    if provider and provider.get("content_status") != "decoded_text":
        errors.append("source_content_partial")
    return messages, more, selected[-1]["message_index"] + 1 if more else None, {
        "project": redact_text(str(session["cwd"] or "unknown")),
        "source_capture": _capture_metadata(session["metadata"]),
        "source_coverage": coverage, "trace_marker_coverage": marker_coverage, "reasons": errors,
    }


def _native_page(indexer, session_id, start, limit):
    """Reuse native public renderers; never fall back to private/raw records."""
    if indexer.source not in NATIVE_PUBLIC_SOURCES:
        raise ValueError("problem_compression_source_unsupported")
    table = "session" if indexer.source in ("opencode", "zcode") else "sessions"
    with query_budget(indexer) as conn:
        project = "directory" if table == "session" else "''"
        row = conn.execute(f"SELECT SUBSTR({project},1,4096) AS cwd FROM {table} WHERE id=?",
                           (session_id,)).fetchone()
        if row is None:
            raise ValueError("session_not_found")
    # One projection pass per page: reading each slot on its own re-ran the
    # numbered whole-session window once per message.
    messages, more, next_start, errors = read_native_page(indexer, session_id, start, limit)
    if any(message["ts_ms"] is None for message in messages):
        errors.append("native_untimestamped_slots_not_projected")
    return messages, more, next_start, {
        "project": redact_text(str(row["cwd"] or "unknown")),
        "source_capture": {"status": "not_applicable_native_projection"},
        "source_coverage": {"public_projection": "timestamped_native_public_records",
                            "tool_call_identity": "native_public_call_id_when_present"},
        "trace_marker_coverage": {"source": indexer.source, "status": "not_instrumented",
                                  "observed_in_window": 0, "absence_is_not_proof": True,
                                  "effect_assessment": "not_performed"},
        "reasons": errors,
    }


def _followup(text):
    text = text.strip()
    if _NEW_REQUEST.search(text):
        return False
    if text.lower() in {"继续", "继续吧", "好", "好的", "可以", "对", "不对", "continue", "yes", "no", "ok"}:
        return True
    return bool(_FOLLOWUP.search(text) or _STOP.search(text))


def _safe_call_id(message):
    identity = message.get("call_id")
    if not isinstance(identity, str) or not identity:
        return None, "missing_call_id"
    if PLACEHOLDER in identity:
        return None, "projected_call_id_unavailable"
    # Redaction/truncation can make unrelated IDs equal. Never pair those IDs.
    if (message.get("call_id_truncated") or "[REDACTED]" in identity
            or "***" in identity or redact_text(identity) != identity):
        return None, "redacted_or_truncated_call_id"
    return identity, None


def _tool_status(message):
    if message.get("kind") != "tool_result":
        return "unknown"
    summary = message.get("tool_summary") or {}
    status, code = summary.get("exit_status"), summary.get("exit_code")
    if summary.get("is_error") is True or status in ("error", "failed", "failure"):
        return "error"
    if type(code) is int:
        return "ok" if code == 0 else "error"
    return "ok" if status in ("ok", "success", "succeeded", "pass") else "unknown"


def _attempts(messages, all_messages):
    """Only unique complete IDs in this page and segment establish a pair."""
    by_call = {}
    for item in all_messages:
        if item["kind"] not in ("tool_use", "tool_result"):
            continue
        identity, _ = _safe_call_id(item)
        if identity is not None:
            by_call.setdefault(identity, {"tool_use": [], "tool_result": []})[item["kind"]].append(item)
    positions = {item["message_index"] for item in messages}
    consumed, result = set(), []
    for item in messages:
        index = item["message_index"]
        if index in consumed or item["kind"] not in ("tool_use", "tool_result"):
            continue
        identity, issue = _safe_call_id(item)
        pairing, call, output = issue, None, None
        if identity is not None and item.get("call_pairing") == "complete_record":
            # A native terminal tool record holds the call input and its outcome
            # under one id; that is a complete pair, not two half records.
            group = by_call[identity]
            if len(group["tool_use"]) + len(group["tool_result"]) > 1:
                pairing = "ambiguous_call_id"
            else:
                call = output = item
                pairing = "matched_call_id"
        elif identity is not None:
            group = by_call[identity]
            if len(group["tool_use"]) > 1 or len(group["tool_result"]) > 1:
                pairing = "ambiguous_call_id"
            elif group["tool_use"] and group["tool_result"]:
                candidate_call, candidate_output = group["tool_use"][0], group["tool_result"][0]
                if any(candidate["message_index"] not in positions for candidate in (candidate_call, candidate_output)):
                    pairing = "outside_problem_segment"
                elif candidate_call["message_index"] >= candidate_output["message_index"]:
                    pairing = "result_precedes_call"
                else:
                    call, output, pairing = candidate_call, candidate_output, "matched_call_id"
            else:
                pairing = "result_not_in_page" if item["kind"] == "tool_use" else "call_not_in_page"
        if call is None and output is None:
            call, output = (item, None) if item["kind"] == "tool_use" else (None, item)
        # A self-paired record must not appear twice in its own evidence list.
        items = [output] if call is not None and call is output else [
            entry for entry in (call, output) if entry is not None]
        consumed.update(entry["message_index"] for entry in items)
        summary = (call or output).get("tool_summary") or {}
        result.append({
            "id": f"a{len(result)}",
            "tool": _short(summary.get("name") or "unknown", 80), "call_id": item.get("call_id"),
            "call_message_index": call["message_index"] if call else None,
            "result_message_indexes": [output["message_index"]] if output else [],
            "pairing": pairing, "status": _tool_status(output) if output else "unknown",
            "input_excerpt": _short(call["text"]) if call else "unknown",
            "result_excerpts": [_short(output["text"])] if output else [],
            "evidence": [f"m{entry['message_index']}" for entry in items],
            "current_verification": "not_performed", "task_success": "unknown",
        })
    return result


def _trace_events(messages, attempts):
    """Link markers to the same recorded tool message, never infer causal effect."""
    attempts_by_message = {}
    for attempt in attempts:
        message_index = attempt.get("call_message_index")
        if type(message_index) is int:
            attempts_by_message.setdefault(message_index, []).append(attempt)
    events, evidence_refs = [], {}
    for item in messages:
        message_index = item.get("message_index")
        if type(message_index) is not int:
            continue
        for marker in item.get("trace_markers", []):
            safe = _trace_marker_payload(marker)
            if safe is None:
                continue
            marker_index = safe.get("marker_index")
            suffix = str(marker_index) if type(marker_index) is int else str(len(events))
            identity = f"t{message_index}-{suffix}"
            matched = attempts_by_message.get(message_index, [])
            attempt = (matched[0] if len(matched) == 1 and safe["kind"] == "skill"
                       and item.get("kind") == "tool_use" else None)
            event = {
                "id": identity,
                "kind": safe["kind"],
                "event": safe["event"],
                "name": safe.get("name", "unknown"),
                "path": safe.get("path", "unknown"),
                "version": safe.get("version", "unknown"),
                "evidence_origin": safe.get("evidence_origin", "unknown"),
                "message_index": message_index,
                "message_role": item.get("role", "unknown"),
                "message_kind": item.get("kind", "unknown"),
                "raw_ref": safe.get("raw_ref", {}),
                "evidence": [f"m{message_index}"],
                "association": "same_tool_message" if attempt else "same_problem_segment_context",
                "causal_attribution": "not_established",
                "effect_assessment": "not_performed",
            }
            for field in ("content_hash", "hook_event", "tool_name", "request_status",
                          "repository", "git_revision", "blob_sha", "rule_identity_basis",
                          "rule_identity_status", "metadata_truncated", "truncated_fields"):
                if field in safe:
                    event[field] = safe[field]
            if (safe.get("kind") == "skill" and safe.get("rule_identity_status") == "unverified_claim"
                    and safe.get("repository") and safe.get("git_revision")
                    and safe.get("content_hash") and safe.get("path")
                    and not any(safe.get(field + "_truncated") for field in ("path", "repository", "git_revision"))):
                event["rule_identity"] = {
                    "repository": safe["repository"], "path": safe["path"],
                    "git_revision": safe["git_revision"].lower(),
                    "content_hash": safe["content_hash"].lower(),
                    "blob_sha": safe["blob_sha"].lower() if "blob_sha" in safe else None,
                    "basis": "agent_declared", "verification": "unverified_claim",
                }
            if attempt:
                event["attempt_ref"] = attempt["id"]
                attempt.setdefault("trace_event_refs", []).append(identity)
            events.append(event)
            evidence_refs.setdefault(message_index, []).append(identity)
    return events, evidence_refs


def _context_candidates(boundary, attempts, stopping):
    """Expose observable historical gaps, never infer a current task or retry."""
    candidates = []

    def add(identity, question, reason, required, evidence, *, kind='history'):
        candidates.append({'id': identity, 'kind': kind, 'status': 'missing',
                           'question': question, 'reason': reason,
                           'required_evidence': required, 'evidence': list(dict.fromkeys(evidence))[:6],
                           'basis': 'historical_observation', 'current_applicability': 'unknown'})

    if boundary['starts_mid_problem']:
        add('original-request', '这段历史对应的原始要求和后续纠正是什么？',
            '当前公开窗口没有可确认的请求锚点，无法还原问题边界。',
            '同一来源、会话与修订中的原始用户消息及相关纠正。', [])
    if boundary['continues_after_page']:
        add('continuation', '下一页是否有改变本段判断的结果或纠正？',
            '当前页并未覆盖这一段问题的后续记录。',
            '沿同一 index_revision 和 next_start 展开的后续原消息。', [])
    unmatched = [item for item in attempts if item['status'] == 'unknown']
    if unmatched:
        add('tool-result', '这些工具尝试实际返回了什么？',
            '选定窗口缺少可明确配对或判定状态的工具返回，不能按成功继续。',
            '具有可核对调用身份的原始工具输入、返回和结果状态。',
            [ref for item in unmatched for ref in item['evidence']])
    failures = {}
    for attempt in attempts:
        if attempt['status'] == 'error' and attempt['pairing'] == 'matched_call_id':
            key = (attempt['tool'], attempt['input_excerpt'])
            failures.setdefault(key, []).append(attempt)
    repeated = [group for group in failures.values() if len(group) >= 2]
    if repeated:
        add('repeated-failure', '同一工具输入重复失败后，缺少哪项原因或修正证据？',
            '观察到至少两次相同可见输入的结构化失败；片段相同不证明完整命令相同。',
            '完整调用及返回、当前环境状态、后续修正证据；原样重试本身不是新证据。',
            [ref for group in repeated for item in group for ref in item['evidence']], kind='tool')
    if stopping:
        add('stop-condition', '历史停止或等待条件在当前任务中是否仍然成立？',
            '记录含停止或等待措辞；历史指令不能授权当前继续执行。',
            '当前用户指令和所等待材料的当前状态；不得仅凭历史完成声明解除停止。',
            [ref for item in stopping for ref in item['evidence']], kind='project')
    return candidates


def _case(messages, all_messages, *, identity, project, start, page_more, last_group, source_info):
    # Injected envelopes and plain tool traffic stay in the window counts but not
    # in the case body; a case needs the human wording and the signal-bearing
    # records, not every probe the agent ran.
    folded = [{"message_index": item["message_index"], "shell": item["system_shell"]}
              for item in messages if item.get("system_shell")]
    kept = [item for item in messages if not item.get("system_shell")]
    if not kept:
        return None
    first, last = kept[0], kept[-1]
    request = first if (first["role"] == "user" and first["kind"] not in ("tool_use", "tool_result")
                        and not _followup(first["text"]) and not first.get("relay_envelope")) else None
    anchor = request["message_index"] if request else None
    segment_identity = [identity[key] for key in ("source", "store_id", "session_id")]
    segment_identity.extend(["request" if request else "continuation", anchor if request else first["message_index"]])
    digest = hashlib.sha256(json.dumps(segment_identity, ensure_ascii=False).encode()).hexdigest()[:32]
    attempts = _attempts(messages, all_messages)
    trace_events, trace_event_refs = _trace_events(messages, attempts)
    # Retain a tool record only when it failed, changed state or anchors a marker.
    retained_tools = set()
    for attempt in attempts:
        side = _attempt_retention(attempt)
        call_index = attempt["call_message_index"]
        if side in ("call", "both") and type(call_index) is int:
            retained_tools.add(call_index)
        if side in ("result", "both"):
            retained_tools.update(attempt["result_message_indexes"])
    retained_tools.update(item["message_index"] for item in kept if item.get("trace_markers"))
    evidence, requirements, evolution, signals, stop_candidates = [], [], [], [], []
    omitted = []
    for item in messages:
        index, role, kind, text = item["message_index"], item["role"], item["kind"], item["text"]
        if item.get("system_shell"):
            continue
        if kind in ("tool_use", "tool_result") and index not in retained_tools:
            omitted.append(index)
            continue
        if (role == "assistant" and kind not in ("tool_use", "tool_result")
                and item is not last and not item.get("trace_markers")
                and not any(pattern.search(text) for pattern in (_FRICTION, _COMPLETION, _WAIT, _SOLUTION))):
            omitted.append(index)
            continue
        ref = f"m{index}"
        limit = _excerpt_limit(item, conclusion=role == "assistant")
        excerpt = text[:limit]
        entry = {**identity, "id": ref, "kind": "message", "message_index": index,
                 "role": role, "message_kind": kind, "timestamp_ms": item.get("ts_ms"),
                 "text": excerpt, "char_count": item["char_count"], "text_offset": 0,
                 "text_offset_basis": item["text_offset_basis"],
                 "next_text_offset": len(excerpt) if len(excerpt) < item["char_count"] else None,
                 "truncated": len(excerpt) < item["char_count"],
                 "analysis_window_truncated": item["truncated"], "analysis_window_chars": len(text),
                 "binding": "index_revision", "representation": "public_message_window",
                 "call_id": item.get("call_id"), "call_id_truncated": item.get("call_id_truncated", False),
                 "tool_summary_truncated": item.get("tool_summary_truncated", False),
                 "redacted": True, "current_verification": "not_performed"}
        if item.get("tool_summary"):
            entry["tool_summary"] = _visible_summary(item["tool_summary"])
        if trace_event_refs.get(index):
            entry["trace_event_refs"] = trace_event_refs[index]
        evidence.append(entry)
        event_kind = kind
        focus = None
        if role == "user" and kind not in ("tool_use", "tool_result"):
            event_kind = "request" if index == anchor else "user_followup_candidate"
            requirements.append({"id": f"r{index}", "text": _short(text, HUMAN_EXCERPT_CHARS),
                                 "state": "recorded_wording",
                                 "evidence": [ref], "completion": "unknown"})
            if _followup(text):
                focus = _signal("user_correction_or_continuation_candidate", item, _FOLLOWUP,
                                limit=HUMAN_EXCERPT_CHARS)
                signals.append(focus)
            if _STOP.search(text.strip()):
                focus = _signal("user_stop_request", item, _STOP, limit=HUMAN_EXCERPT_CHARS)
                stop_candidates.append(focus)
        if _FRICTION.search(text):
            focus = _signal("friction_candidate", item, _FRICTION, limit=limit)
            signals.append(focus)
        if role == "assistant" and kind not in ("tool_use", "tool_result"):
            if _SOLUTION.search(text):
                event_kind = "proposed_solution_or_explanation"
                focus = _signal(event_kind, item, _SOLUTION, limit=CONCLUSION_EXCERPT_CHARS)
                signals.append(focus)
            if _COMPLETION.search(text):
                event_kind = "assistant_completion_claim"
                focus = _signal(event_kind, item, _COMPLETION, limit=CONCLUSION_EXCERPT_CHARS)
                signals.append(focus)
            if _WAIT.search(text):
                focus = _signal("waiting_wording", item, _WAIT, limit=limit)
                stop_candidates.append(focus)
        if _tool_status(item) == "error":
            focus = _signal("tool_error", item, _FRICTION, basis="structured_tool_result", limit=limit)
            signals.append(focus)
        evolution.append({"id": f"event{index}", "actor": role, "kind": event_kind,
                          "text": focus["text"] if focus else _short(text, limit),
                          "text_offset": focus["text_offset"] if focus else 0,
                          "text_offset_basis": item["text_offset_basis"],
                          "focus_signal": focus["kind"] if focus else None,
                          "evidence": [ref], "replaces": []})
    reasons = list(source_info["reasons"])
    if request is None:
        reasons.append("request_anchor_outside_window_or_unclear")
    if last_group and page_more:
        reasons.append("problem_may_continue_on_next_page")
    if any(item["truncated"] for item in messages):
        reasons.append("message_bodies_truncated")
    if any(item.get("tool_summary_truncated") for item in messages):
        reasons.append("tool_metadata_truncated")
    boundary = {"request_anchor": anchor, "first_message_index": first["message_index"],
                "last_message_index": last["message_index"], "starts_mid_problem": request is None,
                "continues_after_page": bool(last_group and page_more),
                "segmentation": "user_message_heuristic",
                "may_need_merge": request is None,
                "merged_pages": 1, "page_starts": [start]}
    question = (_short(request["text"], HUMAN_EXCERPT_CHARS) if request
                else "原问题不在此窗口或指代未解；需结合前页核对。")
    title = _short(" ".join(request["text"].split()), 100) if request else f"问题续段：消息 {first['message_index']}（原问题待定位）"
    source_capture = source_info["source_capture"]
    return {
        "schema_version": "history.problem-case.v1", "id": "compressed-" + digest,
        "title": title or f"问题候选：消息 {first['message_index']}", "question": question, "project": project,
        "tags": ["自动提炼", "待核对", *sorted({signal["kind"] for signal in signals})],
        "interpretation": "rule_derived_draft", "source_verification": "indexed_public_windows",
        "current_verification": "not_performed",
        "now": {"judgment": "已定位问题候选及公开证据；因果、采用方案和解决状态尚未判断。",
                "adopted": "unknown", "task_status": "unknown", "knowledge_value": "unassessed",
                "applicability": "unknown", "remaining": ["核对原始需求、后续纠正、实际效果与当前适用条件。", *[
                    reason if isinstance(reason, str) else json.dumps(reason, ensure_ascii=False) for reason in reasons]]},
        "requirements": requirements, "evolution": evolution,
        "reuse": {"conditions": "与所列原始请求及环境逐项核对；历史动作仅供参考。",
                  "steps": ["先核对本案例的原始需求、后续纠正与当前任务是否一致。",
                            "按 attempts.evidence 打开工具输入、返回与效果证据，核清失败、成功和未知各指什么。",
                            "找到明确且仍适用的解决证据后，再决定当前动作；历史尝试不是默认执行步骤。"],
                  "avoid": ["不要把助手完成声明、工具成功状态或时间先后当作任务完成与因果证明。"],
                  "unknowns": ["根因", "已证实的解决办法", "当前环境适用性"]},
        "evidence": evidence, "attempts": attempts, "signals": signals,
        "trace_events": trace_events,
        "trace_marker_coverage": {**source_info.get("trace_marker_coverage", {
            "status": "unknown", "absence_is_not_proof": True,
            "effect_assessment": "not_performed"}), "observed_in_case": len(trace_events)},
        "context_candidates": _context_candidates(boundary, attempts, stop_candidates),
        "stopping": {"reason": "unknown", "candidates": stop_candidates,
                     "boundary": "page_end" if last_group and page_more else "indexed_end" if last_group else "next_request"},
        "compression": {"partial": bool(reasons), "coverage": "public_message_windows_not_complete_problem",
                        "source_capture": source_capture, "source_coverage": source_info["source_coverage"],
                        "boundary": boundary, "reasons": reasons,
                        "omitted_non_signal_message_indexes": omitted,
                        "folded_system_envelopes": folded,
                        "inspected_message_count": len(messages), "retained_message_count": len(evidence)},
    }


def _merge_previous_page(previous, cases, *, identity, start):
    """Fold a leading page-boundary continuation back into its open case.

    The caller passes the packet it already read for the preceding window. Only
    that explicit, revision-bound packet can rejoin a fragment, so a page is
    never silently recomputed from an unverified neighbor.
    """
    for key in ("source", "store_id", "session_id", "index_revision"):
        if previous.get(key) != identity[key]:
            raise ValueError("previous_page_mismatch")
    if previous.get("next_start") != start or not isinstance(previous.get("cases"), list):
        raise ValueError("previous_page_mismatch")
    earlier = previous["cases"]
    if not earlier or not cases:
        return cases
    open_case, head = earlier[-1], cases[0]
    if not open_case["compression"]["boundary"].get("continues_after_page"):
        return cases
    if not head["compression"]["boundary"]["starts_mid_problem"]:
        return cases
    return [*earlier[:-1], _merge_cases(open_case, head), *cases[1:]]


def _clone(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _merge_cases(earlier, later):
    """Join two windows of one problem without inventing a new anchor.

    The result keeps the earlier identity, request anchor and title, so saving it
    updates that generated case as a wider window instead of adding a headless
    fragment. Attempt ids are renumbered because both windows start at a0.
    """
    merged = _clone(earlier)
    seen = {item.get("message_index") for item in merged["evidence"]}
    for item in later["evidence"]:
        if item.get("message_index") not in seen:
            merged["evidence"].append(_clone(item))
            seen.add(item.get("message_index"))
    merged["evidence"].sort(key=lambda item: item.get("message_index") or 0)
    for group in ("requirements", "evolution", "signals", "trace_events"):
        merged[group] = [*merged[group], *(_clone(item) for item in later[group])]
    offset = len(merged["attempts"])
    renumbered = {}
    for number, attempt in enumerate(later["attempts"]):
        item = _clone(attempt)
        renumbered[attempt["id"]] = "a" + str(offset + number)
        item["id"] = renumbered[attempt["id"]]
        merged["attempts"].append(item)
    for event in merged["trace_events"]:
        attempt_id = event.get("attempt_ref")
        if attempt_id in renumbered:
            event["attempt_ref"] = renumbered[attempt_id]
    merged["tags"] = sorted(set(merged["tags"]) | set(later["tags"]))
    earlier_compression, later_compression = earlier["compression"], later["compression"]
    boundary = {**earlier_compression["boundary"],
                "last_message_index": later_compression["boundary"]["last_message_index"],
                "continues_after_page": later_compression["boundary"]["continues_after_page"],
                "request_anchor": earlier_compression["boundary"]["request_anchor"],
                "starts_mid_problem": earlier_compression["boundary"]["starts_mid_problem"],
                "merged_pages": earlier_compression["boundary"].get("merged_pages", 1) + 1,
                "page_starts": [*earlier_compression["boundary"].get("page_starts", []),
                                *later_compression["boundary"].get("page_starts", [])]}
    reasons = [reason for reason in earlier_compression["reasons"]
               if reason != "problem_may_continue_on_next_page"]
    for reason in later_compression["reasons"]:
        if reason != "request_anchor_outside_window_or_unclear" and reason not in reasons:
            reasons.append(reason)
    merged["stopping"] = {**later["stopping"], "candidates": [
        *merged["stopping"]["candidates"],
        *[item for item in later["stopping"]["candidates"]
          if item not in merged["stopping"]["candidates"]]]}
    merged["context_candidates"] = _context_candidates(boundary, merged["attempts"],
                                                      merged["stopping"]["candidates"])
    omitted = sorted(set(earlier_compression["omitted_non_signal_message_indexes"])
                     | set(later_compression["omitted_non_signal_message_indexes"]))
    merged["compression"] = {
        **earlier_compression, "partial": bool(reasons), "boundary": boundary, "reasons": reasons,
        "omitted_non_signal_message_indexes": omitted,
        "folded_system_envelopes": [*earlier_compression.get("folded_system_envelopes", []),
                                    *later_compression.get("folded_system_envelopes", [])],
        "inspected_message_count": (earlier_compression["inspected_message_count"]
                                    + later_compression["inspected_message_count"]),
        "retained_message_count": len(merged["evidence"])}
    earlier_reasons = {json.dumps(item, ensure_ascii=False, sort_keys=True)
                       for item in earlier_compression["reasons"]}
    remaining = [item for item in merged["now"]["remaining"]
                 if json.dumps(item, ensure_ascii=False, sort_keys=True) not in earlier_reasons]
    remaining.extend(reason if isinstance(reason, str) else json.dumps(reason, ensure_ascii=False)
                     for reason in reasons)
    merged["now"]["remaining"] = remaining
    merged["trace_marker_coverage"]["observed_in_case"] = len(merged["trace_events"])
    return merged

def compress(indexer, session_id, *, source, store_id, index_revision, start=0, limit=100,
             system="unknown", previous=None):
    """Return candidate cases; ``start`` is an absolute message-slot lower bound.

    Paging never consumes prior summaries as facts. A caller that continues a
    session passes the packet it already read as ``previous`` so a leading
    boundary fragment is rejoined to the open case; unchanged fragments keep
    explicit continuation markers until reviewed.
    """
    if not isinstance(session_id, str) or not session_id or len(session_id) > 512:
        raise ValueError("session_id_required")
    if not isinstance(source, str) or source != indexer.source:
        raise ValueError("source_identity_mismatch")
    if not isinstance(store_id, str) or not store_id:
        raise ValueError("store_id_required")
    if not isinstance(index_revision, str) or not index_revision:
        raise ValueError("index_revision_required")
    if type(start) is not int or start < 0:
        raise ValueError("invalid_start")
    if type(limit) is not int or not 1 <= limit <= MAX_MESSAGES:
        raise ValueError("invalid_limit")
    if not isinstance(system, str) or not system:
        raise ValueError("system_identity_required")
    if previous is not None and not isinstance(previous, dict):
        raise ValueError("previous_page_packet_required")
    loader = _indexed_page if uses_message_index(indexer) else _native_page
    messages, more, next_start, info = loader(indexer, session_id, start, limit)
    capture = info["source_capture"]
    if capture.get("partial") or capture.get("trailing_bytes", 0) > 0:
        info["reasons"].append("source_capture_partial")
    if (capture.get("index_coverage") == "partial" or capture.get("lossy_fields", 0)
            or capture.get("skipped_lines", 0)):
        info["reasons"].append("source_projection_partial")
    if capture.get("index_coverage") == "images_omitted" or capture.get("image_fields", 0):
        info["reasons"].append("source_projection_images_omitted")
    identity = dict(system=system, source=source, store_id=store_id,
                    session_id=session_id, index_revision=index_revision)
    groups = []
    for message in messages:
        # Only human wording opens a problem: injected envelopes and relayed
        # answers stay in the window without becoming new cases.
        shell = (_shell_kind(message["text"])
                 if message["role"] == "user" and message["kind"] not in ("tool_use", "tool_result")
                 else None)
        if message["role"] == "user" and message["kind"] not in ("tool_use", "tool_result") and shell is None:
            if _REPLY_ENVELOPE.match(message["text"].strip()):
                message["relay_envelope"] = True
            elif not _followup(message["text"]):
                message["new_request"] = True
        message["system_shell"] = shell
        if not groups or message.get("new_request"):
            groups.append([])
        groups[-1].append(message)
    cases = [case for case in (_case(group, messages, identity=identity, project=info["project"],
                                     start=start, page_more=more, last_group=n == len(groups) - 1,
                                     source_info=info)
                               for n, group in enumerate(groups)) if case is not None]
    if previous is not None:
        cases = _merge_previous_page(previous, cases, identity=identity, start=start)
    return {
        "schema_version": SCHEMA_VERSION, **identity, "authorization": "context_only",
        "interpretation": "rule_derived_draft", "current_verification": "not_performed",
        "cases": cases, "start": start, "has_more": more, "next_start": next_start,
        "partial": bool(start or more or info["reasons"] or any(case["compression"]["partial"] for case in cases)),
        "coverage": {"scope": "public_message_windows", "complete_problem": False,
                     "first_message_index": messages[0]["message_index"] if messages else None,
                     "last_message_index": messages[-1]["message_index"] if messages else None,
                     "message_count": len(messages), "source_coverage": info["source_coverage"],
                     "reasons": info["reasons"]},
        "source_capture": capture, "trace_marker_coverage": info.get("trace_marker_coverage", {
            "status": "unknown", "absence_is_not_proof": True, "effect_assessment": "not_performed"}),
        "freshness": "unknown", "redacted": True,
        "limits": {"max_messages": MAX_MESSAGES, "requested_messages": limit,
                   "body_page_chars": BODY_PAGE_CHARS, "excerpt_chars": EXCERPT_CHARS,
                   "human_excerpt_chars": HUMAN_EXCERPT_CHARS,
                   "conclusion_excerpt_chars": CONCLUSION_EXCERPT_CHARS,
                   "tool_metadata_chars": METADATA_CHARS},
        "extraction_guidance": [
            "这是带原始定位的自动候选；核对需求、纠偏、尝试、停止与效果，再写可复用解释。",
            "顺序相邻与词语命中只提供线索；没有证据时保留根因、解决状态和贡献归属为 unknown。",
            "使用同一 index_revision 和 next_start 继续读取；把上一页 packet 作为 previous 传入时，页首续段会并回未完结的问题锚点，否则续段单独保留、不能当作独立结论。",
            "消息被截断时按 evidence.next_text_offset 展开；隐藏块和未支持的来源内容不在覆盖内。",
            "无明确信号的中间助手解释可省略；省略序号保留在 compression.omitted_non_signal_message_indexes。",
            "工具调用仅按同页同问题的唯一完整 call ID 配对；结果成功不等于任务成功。",
            "trace_events 只记录已捕获的 Skill/规则标记；same_tool_message 是同一记录关联，same_problem_segment_context 只是上下文，不证明因果或效果。",
            "未观察到 marker 不证明未使用 Skill；没有历史版本哈希时保留 unknown，不用当前文件补写。",
            "查询和生成不会执行历史命令、调用模型或写入案例文件。"
        ],
        "redaction_notice": "Common secret spans are masked; this is not complete anonymisation.",
    }

"""Narrow recorded markers, without inferring successful loading or effects.

Callers must pass the original native role, prompt and tool input. A request or
agent declaration is evidence of that event only; it does not establish that a
skill ran, a plugin was installed, or the completed work benefited from it.
"""

import hashlib
import json
import re

from .evidence import redact_text

LEARNING_OUTPUT_STYLE_PREFIX = (
    "You are in 'learning' output style mode, which combines interactive "
    "learning with educational explanations."
)
DECLARED_MARKER_PREFIX = '[[tracemesh:skill-trigger]] '
DECLARATION_CHARS = 2048
FIELD_CHARS = 128
_DECLARED_FIELDS = {'name', 'skill', 'path', 'version', 'content_hash',
                    'repository', 'git_revision', 'blob_sha'}
_SHA256 = re.compile(r'[0-9a-fA-F]{64}\Z')
_GIT_OID = re.compile(r'(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z')
_REPOSITORY = re.compile(r'(?!\.{1,2}/)[A-Za-z0-9_.-]{1,100}/(?!\.{1,2}\Z)[A-Za-z0-9_.-]{1,100}\Z')


def _text_field(marker, key, value):
    """Redact complete values before clipping, so clipping cannot split secrets."""
    safe = redact_text(value)
    marker[key] = safe[:FIELD_CHARS]
    marker[key + '_truncated'] = len(safe) > FIELD_CHARS


def _skill_marker(name, event, origin, *, path='unknown', version='unknown'):
    marker = {'kind': 'skill', 'event': event, 'evidence_origin': origin}
    for key, value in (('name', name), ('path', path), ('version', version)):
        _text_field(marker, key, value)
    return marker


def _nonempty_text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def style_markers(role, text):
    """Recognise the installed learning prompt in native system/developer text."""
    if role not in ('system', 'developer') or not isinstance(text, str):
        return []
    if not text.strip().startswith(LEARNING_OUTPUT_STYLE_PREFIX):
        return []
    return [{'kind': 'output_style', 'name': 'learning-output-style',
             'event': 'context_injected', 'evidence_origin': 'recorded_prompt',
             'content_hash': hashlib.sha256(text.encode('utf-8')).hexdigest()}]


def skill_tool_markers(tool_name, raw_input, *, name_keys=('skill',)):
    """Record native Skill requests; ordinary reads and mentions are not calls."""
    if not isinstance(tool_name, str) or tool_name.casefold() != 'skill':
        return []
    if isinstance(raw_input, str):
        try:
            raw_input = json.loads(raw_input)
        except (TypeError, ValueError, RecursionError):
            return []
    if not isinstance(raw_input, dict):
        return []
    name = next((text for key in name_keys if (text := _nonempty_text(raw_input.get(key)))), None)
    if not name:
        return []
    return [_skill_marker(name, 'invocation_requested', 'native_tool_call')]

# Explicit file-read tools only. A plain mention of a path is not a read.
_READ_TOOLS = frozenset({'read', 'read_file', 'readfile', 'view_file', 'open_file',
                         'read_file_content', 'default_api:read_file'})
_READ_INPUT_KEYS = ('file_path', 'path', 'Path', 'AbsolutePath', 'filepath', 'fileName')
_SKILL_PATH_RE = re.compile(r"(?<![\w./~$-])(/[^\s\"'`;|&<>()$]*?/skills/[\w.+-]+/SKILL\.md)(?![\w.-])")
_READ_COMMANDS = ('cat', 'head', 'tail', 'less', 'more', 'bat', 'sed', 'nl', 'awk')
_SHELL_TEXT_CHARS = 262144
_SHELL_MARKERS_PER_CALL = 32


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_marker_field')
        result[key] = value
    return result


def declared_skill_markers(role, text):
    """Accept only a complete standalone assistant declaration, never examples."""
    if role != 'assistant' or not isinstance(text, str) or len(text) > DECLARATION_CHARS:
        return []
    body = text.strip()
    if not body.startswith(DECLARED_MARKER_PREFIX):
        return []
    try:
        value = json.loads(body[len(DECLARED_MARKER_PREFIX):], object_pairs_hook=_unique_fields)
    except (TypeError, ValueError, RecursionError):
        return []
    if not isinstance(value, dict) or not value.keys() <= _DECLARED_FIELDS:
        return []
    name = _nonempty_text(value.get('name'))
    skill = _nonempty_text(value.get('skill'))
    if ('name' in value and not name) or ('skill' in value and not skill):
        return []
    if not (name or skill) or (name and skill and name != skill):
        return []
    fields = {}
    for key in ('path', 'version'):
        fields[key] = _nonempty_text(value[key]) if key in value else 'unknown'
        if not fields[key]:
            return []
    content_hash = value.get('content_hash')
    if 'content_hash' in value and (
        not isinstance(content_hash, str) or not _SHA256.fullmatch(content_hash)
    ):
        return []
    marker = _skill_marker(name or skill, 'agent_declared', 'agent_marker', **fields)
    if content_hash is not None:
        marker['content_hash'] = content_hash.lower()
    identity_fields = ('repository', 'git_revision', 'blob_sha')
    identity_present = any(key in value for key in identity_fields)
    if identity_present:
        repository = value.get('repository')
        git_revision = value.get('git_revision')
        blob_sha = value.get('blob_sha')
        relative_path = fields['path']
        parts = relative_path.split('/') if isinstance(relative_path, str) else []
        if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
                or not isinstance(git_revision, str) or not _GIT_OID.fullmatch(git_revision)
                or not isinstance(content_hash, str) or not _SHA256.fullmatch(content_hash)
                or not relative_path or relative_path == 'unknown' or len(relative_path) > FIELD_CHARS
                or relative_path.startswith('/') or '\\' in relative_path or ':' in relative_path
                or any(part in ('', '.', '..', '.git') for part in parts)
                or (blob_sha is not None and
                    (not isinstance(blob_sha, str) or not _GIT_OID.fullmatch(blob_sha)))):
            return []
        marker.update(repository=redact_text(repository), git_revision=git_revision.lower(),
                      rule_identity_basis='agent_declared',
                      rule_identity_status='unverified_claim')
        if blob_sha is not None:
            marker['blob_sha'] = blob_sha.lower()
    return [marker]


def _skill_path(value, cwd):
    if not isinstance(value, str) or len(value) > 4096 or len(value.splitlines()) != 1 or any(c in value for c in "\r\n"):
        return None
    path = value.strip()
    if len(path) >= 2 and path[0] == path[-1] and path[0] in "\"'":
        path = path[1:-1]
    # Lexical validation only. Never resolve a recorded path against today's disk.
    if not path or any(ord(c) < 32 or c in "\"'\\:;|&\x60$<>()*?{}!#" for c in path):
        return None
    parts = path.split('/')
    if '..' in parts or '//' in path or len(parts) < 3 or parts[-3] != 'skills' or parts[-1] != 'SKILL.md':
        return None
    if not re.fullmatch(r'[\w.+-]+', parts[-2]) or parts[-2] in ('.', '..'):
        return None
    # An absolute path may contain spaces. A relative path needs a recorded
    # working directory and must not be a command followed by an argument.
    if not path.startswith('/'):
        if not cwd or not cwd.startswith('/') or any(c.isspace() for c in path) or path.startswith(('~', '-')):
            return None
        path = cwd.rstrip('/') + '/' + path.removeprefix('./')
    elif re.search(r'\s+(?:/|--?|\./|[~$])', path) or re.match(r'^/(?:usr/)?bin/[^/ ]+\s', path):
        return None
    return path


def _file_read_marker(path, tool_name):
    marker = _skill_marker(path.split('/')[-2], 'skill_file_read', 'native_tool_call', path=path)
    marker.update(tool_name=redact_text(tool_name)[:FIELD_CHARS], request_status='requested')
    return marker


def _read_input_paths(raw_input):
    """Only structured path fields of an explicit read tool, never free text."""
    if isinstance(raw_input, str):
        if len(raw_input) > 16384:
            return []
        try:
            raw_input = json.loads(raw_input, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            return []
    if not isinstance(raw_input, dict):
        return []
    return [raw_input[key] for key in _READ_INPUT_KEYS if key in raw_input]


def skill_file_read_markers(tool_name, raw_input, cwd=''):
    """Record an explicit read of skills/<name>/SKILL.md; mentions are ignored."""
    if not isinstance(tool_name, str) or tool_name.casefold() not in _READ_TOOLS:
        return []
    paths = []
    for value in _read_input_paths(raw_input):
        path = _skill_path(value, cwd)
        if path is not None:
            paths.append(path)
    return [_file_read_marker(path, tool_name) for path in dict.fromkeys(paths)]


def shell_skill_file_reads(text, cwd=''):
    """Whitelisted paths passed to bounded read-only commands in a recorded shell.

    Only a direct content command (cat/head/tail/less/more/bat/sed/nl/awk) counts.
    Redirects, echo, quoted examples and relative paths are excluded.
    """
    if not isinstance(text, str) or len(text) > _SHELL_TEXT_CHARS:
        return []
    found = []
    for match in _SKILL_PATH_RE.finditer(text):
        path = _skill_path(match.group(1), cwd)
        if path is None:
            continue
        prefix = text[max(0, match.start() - 160):match.start()]
        # A command fragment ends at a shell/JS separator; keep the last one.
        fragment = re.split(r'(?:;|&&|\|\||\r?\n)', prefix)[-1].rsplit('\x60', 1)[-1]
        if '>' in fragment or 'echo' in fragment:
            continue
        hit = None
        for command in _READ_COMMANDS:
            candidate = re.search(r'(?:^|[^\w-])' + command + r'\b', fragment)
            if candidate is not None and (hit is None or candidate.end() > hit.end()):
                hit = candidate
        if hit is None:
            continue
        tail = fragment[hit.end():].replace('"', '').replace("'", '')
        if not re.fullmatch(r'(?:\s+(?:-[^\s]+|[^/\s$][^\s]*))*\s*', tail):
            continue
        found.append(path)
    return list(dict.fromkeys(found))[:_SHELL_MARKERS_PER_CALL]


def shell_skill_file_read_markers(text, tool_name, cwd=''):
    return [_file_read_marker(path, tool_name) for path in shell_skill_file_reads(text, cwd)]


def agy_skill_file_reads(record, line_no, cwd=''):
    """Yield indexed call numbers and whitelisted, transcript-located requests."""
    if record.get('source') != 'MODEL' or record.get('type') != 'PLANNER_RESPONSE':
        return
    calls = record.get('tool_calls')
    step = record.get('step_index')
    if not isinstance(calls, list) or type(step) is not int or step < 0:
        return
    for index, call in enumerate(calls):
        if not isinstance(call, dict) or call.get('name') not in ('read_file', 'view_file', 'default_api:read_file'):
            continue
        args = call.get('args')
        if isinstance(args, str) and len(args) <= 16384:
            try:
                args = json.loads(args, object_pairs_hook=_unique_fields)
            except (ValueError, RecursionError):
                continue
        if not isinstance(args, dict):
            continue
        paths = {key: _skill_path(args[key], cwd) for key in ('Path', 'AbsolutePath', 'path') if key in args}
        if not paths or None in paths.values() or len(set(paths.values())) != 1:
            continue
        key, path = next(iter(paths.items()))
        marker = _skill_marker(path.split('/')[-2], 'skill_file_read', 'transcript_tool_call', path=path)
        marker.update(raw_ref={'line_no': line_no, 'record_id': str(step),
                               'json_pointer': f'/tool_calls/{index}/args/{key}'},
                      tool_name=call['name'], request_status='requested')
        yield index, marker

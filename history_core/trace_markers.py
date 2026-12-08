"""Narrow recorded markers, without inferring successful loading or effects.

Callers must pass the original native role, prompt and tool input. A request or
agent declaration is evidence of that event only; it does not establish that a
skill ran, a plugin was installed, or the completed work benefited from it.
"""

import hashlib
import json
import re
import shlex
from pathlib import PurePosixPath as Path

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

_SCRIPT_SKILLS = {'mesh_xray.py': 'blender-mesh-xray',
                  'audit_blend_materials.py': 'blender-material-lookdev',
                  'audit_texture_inpaint.py': 'blender-material-lookdev',
                  'sla_factory_gate.py': 'figurine-pose-qa',
                  'studio_runner.py': 'studio-production-workflow'}
_REPO_ENTRYPOINTS = {
    ('blender','tools','hand-engine','hand.py'): 'blender-arp-rig-locomotion',
    ('blender','tools','workflow','studio_runner.py'): 'studio-production-workflow',
    ('blender','tools','figurine-pose-qa','figurine_pose_qa','sla_factory_gate.py'): 'figurine-pose-qa',
}

_SCRIPT_TOOLS = {'bash', 'shell', 'terminal', 'exec_command', 'run_command',
                 'execute_command', 'run_shell_command', 'shell_command', 'exec', 'repl'}
_JS_LITERAL = re.compile(r'(?m)^[ \t]*(?:(?:const|let)\s+\w+\s*=\s*)?(?:await[ \t]+)?(?:tools\.)?exec_command\s*\(\s*\{\s*(?:cmd|"cmd")\s*:\s*("(?:[^"\\]|\\.)*")\s*[,}]')
_PYTHON = re.compile(r'python(?:3(?:\.\d+)?)?\Z')


# CodeBuddy's native REPL calls Bash. Restrict to literal first command
# argument at a statement boundary; template interpolation is not evidence.
_REPL_LITERAL = re.compile(r"""(?m)^[ \t]*(?:(?:const|let)\s+\w+\s*=\s*)?(?:return[ \t]+)?await[ \t]+Bash\s*\(\s*\{\s*(?:command|"command")\s*:\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\x60[^\x60\\$]*\x60)\s*[,}]""")


def _js_commands(code, pattern):
    if not isinstance(code, str) or len(code) > _SHELL_TEXT_CHARS:
        return
    # Avoid strings in block comments/examples. Preserve newline boundaries
    # and refuse escaped single-quoted strings we cannot decode as JSON.
    if '/*' in code or '*/' in code:
        return
    for m in pattern.finditer(code):
        literal = m[1]
        if literal.startswith('"'):
            try:
                yield json.loads(literal)
            except ValueError:
                continue
        elif '\\' not in literal:
            yield literal[1:-1]


def _commands(tool, raw):
    if isinstance(raw, str):
        if len(raw) > _SHELL_TEXT_CHARS:
            return
        try:
            raw = json.loads(raw, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            if tool == 'exec':
                yield from _js_commands(raw, _JS_LITERAL)
            return
    if isinstance(raw, dict):
        if tool == 'repl':
            yield from _js_commands(raw.get('code'), _REPL_LITERAL)
            return
        commands = {raw[k] for k in ('cmd', 'command') if isinstance(raw.get(k), str)}
        if len(commands) == 1:
            yield commands.pop()


def _shell_segments(command):
    """Split at real shell separators, not quotes, escapes, or comments."""
    start, quote, escaped, comment = 0, '', False, False
    for i, ch in enumerate(command):
        if comment:
            if ch == '\n':
                start, comment = i+1, False
            continue
        if escaped:
            escaped = False
            continue
        if ord(ch) == 92 and quote != "'":
            escaped = True
        elif quote:
            if ch == quote:
                quote = ''
        elif ch in ("'", '"'):
            quote = ch
        elif ch == '#' and (i == start or command[i-1].isspace()):
            yield command[start:i]
            comment = True
        elif ch in ';|&\n':
            yield command[start:i]
            start = i+1
    if not (quote or escaped or comment):
        yield command[start:]


def _script_tokens(command):
    if len(command) > _SHELL_TEXT_CHARS or any(x in command for x in ('<<', '\x60', '$(')):
        return  # no generated code, substitutions or heredocs
    parts = _shell_segments(command)
    for part in parts:
        try:
            words = shlex.split(part, comments=True)
        except ValueError:
            continue
        if not words:
            continue
        exe = Path(words[0]).name
        if exe == 'systemd-run':
            n = 1
            while n < len(words) and words[n].startswith('-'):
                n += 2 if words[n] in ('-p', '--property') else 1
            words = words[n:]
            exe = Path(words[0]).name if words else ''
        if _PYTHON.fullmatch(exe):
            script = next((w for w in words[1:] if w not in ('-u', '-B', '-I', '-E', '-s', '-S', '-O', '-OO', '--')), '')
        elif exe in ('blender', 'blender-bin') and '--python' in words:
            at = words.index('--python') + 1
            script = words[at] if at < len(words) else ''
        else:
            script = words[0] if words else ''
        if re.fullmatch(r'[\w./+~ -]+\.py', script) and not script.startswith('-') and '..' not in script.split('/'):
            yield script, words[words.index(script)+1:]


_SHOT_ENTRY = ('blender', 'tools', 'shot-replication')
# Exact declarative wrapper recorded in native Codex logs. Never evaluate JS.
_BATCH = re.compile(
    r'\s*const cwd=("(?:[^"\\]|\\.)*");\s*const cmds=(\[.*\]);\s*'
    r'for\(const \[i,r\] of \(await Promise\.allSettled\(cmds\.map\(\(\[_,cmd\]\)=>'
    r'tools\.exec_command\(\{cmd,workdir:cwd,max_output_tokens:\d+\}\)\)\)\)\.entries\(\)\)'
    r'\{text\(cmds\[i\]\[0\]\);text\(r\.value\?\.output\?\?r\.reason\);\}\s*', re.S)


def _shot_inputs(tool, raw):
    if tool != 'exec' or not isinstance(raw, str) or len(raw) > _SHELL_TEXT_CHARS:
        return []
    m = _BATCH.fullmatch(raw)
    if not m:
        return []
    try:
        cwd, commands = map(json.loads, m.groups())
    except (ValueError, RecursionError):
        return []
    if not cwd.startswith('/') or not isinstance(commands, list) or not 1 <= len(commands) <= 12:
        return []
    if any(not isinstance(pair, list) or len(pair) != 2
           or not isinstance(pair[0], str) or not 1 <= len(pair[0]) <= 64
           or not re.fullmatch(r'[\w .:/+-]+', pair[0])
           or not isinstance(pair[1], str) for pair in commands):
        return []
    if len({pair[0] for pair in commands}) != len(commands):
        return []
    return [(label, command, cwd) for label, command in commands]


def _shot_operation(parts, tail):
    if parts[-4:-1] != _SHOT_ENTRY or '-h' in tail or '--help' in tail:
        return None
    if parts[-1] == 'shot_dna_gate.py' and tail and tail[0] in ('validate-dna','check-gate'):
        if '--dna' in tail and (tail[0] == 'validate-dna' or '--candidate' in tail):
            return tail[0]
    if parts[-1] == 'motion_timeline_gate.py' and all(x in tail for x in ('--blend','--dna','--out')):
        return 'motion-timeline'
    return None


def _script_cwd(raw, fallback):
    if isinstance(raw, str) and len(raw) <= _SHELL_TEXT_CHARS:
        try:
            raw = json.loads(raw, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            return fallback
    if isinstance(raw, dict):
        directory = raw.get('workdir') or raw.get('cwd')
        if isinstance(directory, str) and directory.startswith('/'):
            return directory
    return fallback


def _shot_attempts(tool, raw, cwd):
    batch = _shot_inputs(tool, raw)
    commands = batch or [(None, cmd, _script_cwd(raw, cwd)) for cmd in _commands(tool, raw)]
    result = []
    for label, cmd, base in commands:
        for script, tail in _script_tokens(cmd):
            path = Path(script)
            if isinstance(base, str) and base.startswith('/') and not script.startswith(('/', '~')):
                path = Path(base) / path
            operation = _shot_operation(path.parts, tail)
            if operation:
                result.append((label, path.name, operation))
    return result


def shot_gate_receipt_context(tool_name, raw, cwd):
    tool = str(tool_name).casefold()
    if tool not in _SCRIPT_TOOLS:
        return None
    batch = _shot_inputs(tool, raw)
    attempts = _shot_attempts(tool, raw, cwd)
    if len(attempts) != 1:
        return None
    label, leaf, operation = attempts[0]
    if label is None:
        commands = list(_commands(tool, raw))
        if len(commands) != 1 or len([s for s in _shell_segments(commands[0]) if s.strip()]) != 1:
            return None
    else:
        command = next(cmd for name, cmd, _ in batch if name == label)
        # The first command must be the recognized gate; a later command's
        # stdout alone does not prove that the gate produced the first line.
        segment = next(_shell_segments(command), '')
        first = list(_script_tokens(segment))
        base = next(base for name, _, base in batch if name == label)
        if len(first) != 1 or _shot_operation((Path(base) / first[0][0]).parts, first[0][1]) != operation:
            return None
        if re.search(r'\b(echo|printf)\b', command):
            return None
    return (tool, tuple(name for name, _, _ in batch), label, leaf, operation)


def shot_gate_receipt_marker(context, body, is_error):
    # A reported pass token is not host attestation, visual QA, or a script
    # execution/exit guarantee. No command, label, stdout or argument persists.
    if context is None or is_error or not isinstance(body, str) or len(body) > _SHELL_TEXT_CHARS:
        return []
    tool, labels, label, leaf, operation = context
    lines = body.strip().splitlines()
    if labels:
        positions = [[i for i, line in enumerate(lines) if line == label] for label in labels]
        if any(len(pos) != 1 for pos in positions):
            return []
        starts = [pos[0] for pos in positions]
        if starts != sorted(starts):
            return []
        index = labels.index(label)
        lines = lines[starts[index]+1:starts[index+1] if index+1 < len(starts) else len(lines)]
    if not lines:
        return []
    if operation == 'validate-dna':
        passed = lines[0] == 'DNA_VALID' and (labels or len(lines) == 1)
    elif operation == 'motion-timeline':
        passed = lines[0].startswith('Motion Timeline Gate | Blender=') and lines[-1] == 'STATUS: GATE_PASS'
    else:
        try:
            data = json.loads('\n'.join(lines), object_pairs_hook=_unique_fields)
            passed = data['summary']['passed'] is True and data['summary']['failure_count'] == 0 and data['failures'] == []
        except (ValueError, RecursionError, KeyError, TypeError):
            passed = False
    if not passed:
        return []
    row = _skill_marker('shot-replication', 'skill_script_receipt', 'paired_tool_result', path=leaf)
    row.update(tool_name=tool, request_status='reported_pass', operation=operation)
    return [row]


def skill_script_markers(tool_name, raw_input, cwd=""):
    """Observe a narrow tool-call request, never execution success or effects."""
    if not isinstance(tool_name, str) or tool_name.casefold() not in _SCRIPT_TOOLS:
        return []
    tool = tool_name.casefold()
    found = {}
    cwd = _script_cwd(raw_input, cwd)
    for _, leaf, operation in _shot_attempts(tool, raw_input, cwd):
        row = _skill_marker('shot-replication', 'skill_script_requested', 'native_tool_call', path=leaf)
        row.update(tool_name=tool, request_status='requested', operation=operation)
        found[('shot-replication', leaf, operation)] = row
        if len(found) >= _SHELL_MARKERS_PER_CALL:
            return list(found.values())
    for cmd in _commands(tool, raw_input):
        for script, _ in _script_tokens(cmd):
            parts = Path(script).parts
            leaf = parts[-1]
            if isinstance(cwd, str) and cwd.startswith('/') and not script.startswith(('/', '~')):
                parts = (Path(cwd) / script).parts
            skill = next((bucket for suffix, bucket in _REPO_ENTRYPOINTS.items()
                          if parts[-len(suffix):] == suffix), None)
            if len(parts) >= 4 and parts[-4] == 'skills' and parts[-2] == 'scripts':
                expected = _SCRIPT_SKILLS.get(leaf)
                if expected == parts[-3] or (leaf == 'hand.py'
                        and parts[-3] in ('studio-production-workflow','blender-arp-rig-locomotion')):
                    skill = parts[-3]
            if skill and (skill, leaf) not in found:
                # Never expose arguments or unneeded machine paths.
                row = _skill_marker(skill, 'skill_script_requested', 'native_tool_call', path=leaf)
                row.update(tool_name=tool, request_status='requested')
                found[(skill, leaf)] = row
                if len(found) >= _SHELL_MARKERS_PER_CALL:
                    return list(found.values())
    return list(found.values())

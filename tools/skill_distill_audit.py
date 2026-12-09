#!/usr/bin/env python3
"""Audit local SKILL.md files and turn TraceMesh marker evidence into a backlog."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import re
import subprocess
import sys
from textwrap import dedent


AUDIT_PAPER = "https://arxiv.org/abs/2612.12725v1"
DISTILL_PAPER = "https://arxiv.org/abs/2612.11310v1"
ANCHOR_LINES = 40
CHAR_LIMIT = 9000
LINE_LIMIT = 180
SCRIPT_REQUEST = "skill_script_requested"
SCRIPT_RECEIPT = "skill_script_receipt"
MISSED_STATUSES = ("expected_unseen", "late")

FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([^\s`~]*)")
CODE_LANGUAGES = set("""
    sh bash zsh fish ksh shell console shell-session bash-session powershell pwsh cmd bat
    python py python3 js javascript ts typescript ruby rb perl lua r sql go rust rs
    c cpp csharp cs java kotlin swift
""".split())
SHELL_COMMAND = re.compile(
    r"^\s*(?P<prompt>\$\s+)?(?:[A-Za-z_]\w*=\S+\s+)*(?P<command>"
    r"python(?:3(?:\.\d+)?)?|pytest|uv|pip3?|bash|sh|zsh|node|npx|npm|pnpm|bun|"
    r"git|gh|make|docker|podman|cd|ls|pwd|mkdir|cp|mv|cat|sed|rg|grep|find|"
    r"echo|printf|curl|wget|jq|cargo|go|ffmpeg|ffprobe|blender|systemd-run|"
    r"(?:[.~]?/|\.\./)[\w./@+-]+|[\w./-]+\.(?:py|sh|ps1|bat)|[\w-]+-[\w-]+(?=\s+(?:\w[\w-]*\s+)?--)"
    r")(?=\s|$)"
)
SCRIPT_SUFFIXES = {"", ".py", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd"}
BARE_COMMANDS = {"ls", "pwd", "pytest"}
RUN_CUE = re.compile(r"(?:\brun|\bexecute|\binvoke|执行|运行)\s*[:：]?\s*$", re.I)
ORDERED_ITEM = re.compile(r"^\s*\d+[.)][ \t]+\S")
EXPLICIT_STEP = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:\*\*|__)?(?:step\s+\d+\b|步骤\s*\d+|第\s*\d+\s*步)", re.I
)
FILE_ANCHOR = re.compile(
    r"(?<![\w./\\@-])(?:"
    r"(?:~?[\\/]|\.{1,2}[\\/]|[A-Za-z]:[\\/])[\w.@+-]+(?:[\\/][\w.@+-]+)*[\\/]?"
    r"|(?:[\w.@+-]+[\\/])+"
    r"|(?:bin|scripts?|src|lib|tools?|tests?|docs|config|packages)[\\/][\w.@+-]+(?:[\\/][\w.@+-]+)*"
    r"|(?:[\w.@+-]+[\\/])*[\w.@+-]+\.(?:pyw?|sh|bash|zsh|ps1|cmd|bat|m?[jt]sx?|"
    r"rb|go|rs|java|c|cpp|h|sql|html|css|tsx|jsonl?|ya?ml|toml|ini|cfg|md|txt|blend|xml)"
    r"|Makefile|Dockerfile)(?![\w./\\-])",
    re.I,
)
COMMAND_ANCHOR = re.compile(
    r"\bpython(?:3(?:\.\d+)?)?\s+-m\s+[\w.]+|"
    r"(?:\bentry[ -]?point|入口)\s*[:：]\s*(?:`[\w.-]+`|\w+[.-][\w.-]+)",
    re.I,
)
NONLOCAL_REFERENCE = re.compile(r"(?:https?|ssh|ftp)://[^\s`)>\]]+|<[\w -]+>")


def split_frontmatter(lines):
    """Return the frontmatter lines (or None) and the Markdown body."""
    if lines and lines[0].lstrip("\ufeff") == "---":
        for index, line in enumerate(lines[1:], 1):
            if line.rstrip() in {"---", "..."}:
                return lines[1:index], lines[index + 1:]
    return None, lines


def description_length(frontmatter):
    """Measure common inline, folded, and literal description scalars."""
    for index, line in enumerate(frontmatter or []):
        match = re.match(r"description\s*:\s*(.*)", line)
        if not match:
            continue
        value = match[1].strip()
        continuation = []
        for nested in frontmatter[index + 1:]:
            if nested and not nested[0].isspace():
                break
            continuation.append(nested)
        block = dedent("\n".join(continuation)).strip()
        if re.fullmatch(r"[|>][1-9+-]{0,2}(?:\s+#.*)?", value):
            if value.startswith(">"):
                block = re.sub(r"(?<=\S)\n(?=\S)", " ", block)
            return len(block)
        inline = " ".join(part for part in (value, " ".join(block.split())) if part)
        quoted = re.fullmatch(r"(['\"])(.*)\1(?:\s+#.*)?", inline)
        if quoted:
            return len(quoted[2])
        return len(re.split(r"(?:^|\s)#", inline, maxsplit=1)[0].rstrip())
    return 0


def markdown_parts(lines):
    """Keep fenced examples out of the prose list scan."""
    prose, blocks = [], []
    fence = None
    for line in lines:
        if fence is None:
            opening = FENCE.match(line)
            if opening:
                fence, language = opening.groups()
                block = []
            else:
                prose.append(line)
        elif len(line.strip()) >= len(fence) and not line.strip().strip(fence[0]):
            blocks.append((language.lower(), block))
            fence = None
        else:
            block.append(line)
    return prose, blocks


def runnable_block(language, lines):
    lines = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith(("#", "//", "-- "))]
    if language:
        return language in CODE_LANGUAGES and any(line not in ("$", ">", "...") for line in lines)
    return any(runnable_command(line, allow_bare=True) for line in lines)


def runnable_command(snippet, *, allow_bare):
    invocation = SHELL_COMMAND.match(snippet)
    if not invocation:
        return False
    command = invocation["command"]
    if command.startswith(("/", "./", "../", "~/")) and (
        command.endswith("/") or Path(command).suffix.lower() not in SCRIPT_SUFFIXES
    ):
        return False
    return bool(snippet[invocation.end():].strip() or invocation["prompt"] or allow_bare or command in BARE_COMMANDS)


def inline_commands(prose):
    for line in prose:
        for snippet in re.finditer(r"`([^`]+)`", line):
            if runnable_command(snippet[1], allow_bare=bool(RUN_CUE.search(line[:snippet.start()]))):
                return True
    return False


def first_file_anchor(lines):
    for index, line in enumerate(lines[:ANCHOR_LINES], 1):
        local = NONLOCAL_REFERENCE.sub("", line.replace("file://", ""))
        if COMMAND_ANCHOR.search(local) or any(
            match[0].lower() != "skill.md" for match in FILE_ANCHOR.finditer(local)
        ):
            return index
    return None


def audit_skill(path, content):
    lines = content.splitlines()
    frontmatter, body = split_frontmatter(lines)
    description_chars = description_length(frontmatter)
    prose, blocks = markdown_parts(body)
    anchor_line = first_file_anchor(lines)
    ordered = any(EXPLICIT_STEP.match(line) for line in prose) or sum(
        bool(ORDERED_ITEM.match(line)) for line in prose
    ) >= 2
    block_count = sum(runnable_block(*block) for block in blocks)
    has_commands = bool(block_count) or inline_commands(prose)
    bloated = len(content) > CHAR_LIMIT or len(lines) > LINE_LIMIT
    score = (
        30 * bool(anchor_line) + 35 * ordered + 25 * has_commands
        + 5 * (frontmatter is not None) + 5 * bool(description_chars) - 15 * bloated
    )
    recommendations = []
    if not anchor_line:
        recommendations.append("Name the exact target file or script entrypoint in the first 40 lines.")
    if not ordered:
        recommendations.append("Add a numbered Procedure that orders inspection, the change, and verification.")
    if not has_commands:
        recommendations.append("Add a copyable command with concrete inputs and a check for the expected result.")
    if not description_chars:
        recommendations.append("Add a frontmatter description that names the task and when to load the skill.")
    if bloated:
        recommendations.append(
            "Trim for cbc/mcode. Move background and extra examples to a linked reference and keep the procedure inline."
        )
    return {
        "skill": path.parent.name, "path": str(path), "char_count": len(content), "line_count": len(lines),
        "has_frontmatter": frontmatter is not None, "description_chars": description_chars,
        "has_file_anchor": anchor_line is not None, "file_anchor_line": anchor_line,
        "has_ordered_procedure": ordered, "code_block_count": block_count, "has_runnable_commands": has_commands,
        "bloat_flag": bloated, "procedure_deficit_flag": not (ordered and has_commands),
        "effectiveness_score": max(0, score), "recommendations": recommendations,
    }


def audit_skills(skills_dir):
    skills_dir = skills_dir.expanduser()
    if not skills_dir.is_dir():
        raise ValueError(f"skills directory does not exist or cannot be read: {skills_dir}")
    skills, errors = [], []
    for path in sorted(skills_dir.glob("*/SKILL.md")):
        try:
            if path.is_file():
                with path.open(encoding="utf-8", newline="") as handle:
                    skills.append(audit_skill(path, handle.read()))
        except (OSError, UnicodeError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
    skills.sort(key=lambda skill: (-skill["effectiveness_score"], skill["skill"]))
    return {
        "skills_dir": str(skills_dir), "skills": skills, "errors": errors,
        "summary": {
            "skill_count": len(skills), "bloat_count": sum(skill["bloat_flag"] for skill in skills),
            "procedure_deficit_count": sum(skill["procedure_deficit_flag"] for skill in skills),
            "missing_anchor_count": sum(not skill["has_file_anchor"] for skill in skills),
        },
    }


def md_cell(value):
    if value is None:
        return "Unknown"
    return escape(" ".join(str(value).split()), quote=False).translate(str.maketrans({
        "|": "&#124;", "`": "&#96;", "[": "&#91;", "]": "&#93;", "*": "&#42;",
    }))


def audit_markdown(report):
    summary = report["summary"]
    lines = [
        "# Skill procedure audit", "",
        f"Scored {summary['skill_count']} skills in {md_cell(report['skills_dir'])}. "
        f"{summary['bloat_count']} exceed the size limit, {summary['procedure_deficit_count']} have a procedure deficit, "
        f"and {summary['missing_anchor_count']} lack an early file or entrypoint anchor.", "",
        f"The static rubric awards 35 points for ordered steps, 30 for an anchor in the first {ANCHOR_LINES} lines, "
        "25 for runnable-looking code or commands, and 5 each for frontmatter and a description. "
        f"It deducts 15 for more than {CHAR_LIMIT:,} characters or {LINE_LIMIT} lines, with a floor of zero. "
        f"[What Makes an Agent Skill Effective?]({AUDIT_PAPER})", "",
        "| Skill | Score / 100 | Chars | Lines | Frontmatter | Description chars | Anchor line | Ordered | "
        "Runnable blocks | Bloat | Procedure deficit | Recommendations |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | --- | --- | --- |",
    ]
    for skill in report["skills"]:
        cells = (skill["skill"], skill["effectiveness_score"], skill["char_count"], skill["line_count"],
                 "Yes" if skill["has_frontmatter"] else "No", skill["description_chars"],
                 skill["file_anchor_line"] or "—", "Yes" if skill["has_ordered_procedure"] else "No",
                 skill["code_block_count"], "Yes" if skill["bloat_flag"] else "No",
                 "Yes" if skill["procedure_deficit_flag"] else "No", " ".join(skill["recommendations"]) or "—")
        lines.append("| " + " | ".join(map(md_cell, cells)) + " |")
    if report["errors"]:
        lines.extend(["", "## Read errors", ""])
        lines.extend(f"- {md_cell(row['path'])} ({md_cell(row['error'])})" for row in report["errors"])
    return "\n".join(lines) + "\n"


def load_markers(snapshot, start, end):
    if snapshot is not None:
        return json.loads(snapshot.read_text(encoding="utf-8"))
    end = end or datetime.now(timezone.utc).isoformat(timespec="seconds")
    start = start or (datetime.fromisoformat(end) - timedelta(days=7)).isoformat()
    command = [sys.executable, "-m", "history_core", "omni", "markers", "--from", start, "--to", end,
               "--sources", "all", "--slots", "all", "--kind", "skill", "--review-misses", "studio"]
    try:
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                check=True, capture_output=True, encoding="utf-8")
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = ((getattr(exc, "stderr", None) or "").strip() or str(exc)).splitlines()[-1]
        raise ValueError(f"Could not query TraceMesh markers ({detail}). Use --markers-json for a saved snapshot.") from exc
    return json.loads(result.stdout)


def evidence_location(row):
    if not row:
        return None
    locator = {key: row[key] for key in ("activity_ts_ms", "message_index", "event") if key in row}
    locator["raw_ref"] = {key: value for key, value in row.get("raw_ref", {}).items()
                          if key in ("record_id", "line_no", "json_pointer")}
    return locator


def missed_backlog(items):
    # Mirror the upstream opportunity key so conflicting copies stay unknown.
    opportunities = defaultdict(list)
    for item in items:
        source, session_id, skill = (item.get(key) for key in ("source", "session_id", "skill"))
        if not all((source, session_id, skill)):
            continue
        family = session_id.split("@recording-", 1)[0] if source == "codex" else session_id
        first = item.get("first_request") or {}
        raw = first.get("raw_ref") or {}
        position = raw.get("record_id") or raw.get("line_no", first.get("message_index"))
        opportunities[source, family, skill, first.get("activity_ts_ms"), position].append(item)

    by_skill = defaultdict(list)
    for copies in opportunities.values():
        status = copies[0].get("status")
        if status in MISSED_STATUSES and all(copy.get("status") == status for copy in copies):
            by_skill[copies[0]["skill"]].append(copies[0])

    def trajectory_order(item):
        timestamp = (item.get("first_request") or {}).get("activity_ts_ms") or 0
        return (item["status"] != "expected_unseen", -timestamp, item["source"], item["session_id"])

    backlog = []
    for skill, candidates in by_skill.items():
        counts = Counter(item["status"] for item in candidates)
        trajectories = []
        for item in sorted(candidates, key=trajectory_order)[:2]:
            trajectories.append({
                **{key: item.get(key) for key in ("source", "session_id", "store_key", "slot", "status", "reason")},
                **{key: evidence_location(item.get(key)) for key in ("first_request", "reminder", "first_event")},
            })
        backlog.append({"skill": skill, "expected_unseen": counts["expected_unseen"], "late": counts["late"],
                        "trajectories": trajectories})
    return sorted(backlog, key=lambda row: (-row["expected_unseen"], -row["late"], row["skill"]))


def receipt_gap(data):
    events = data.get("by_event")
    event_coverage = data.get("event_coverage") or {}
    coverage = event_coverage.get(SCRIPT_RECEIPT) or {}
    groups = data.get("groups")
    codex_counts = Counter()
    # Group totals are complete even when the detail page is truncated. Slot groups can overlap.
    grouped_by_engine = groups is not None and all(
        "source" in group and "event" in group and "slot" not in group for group in groups
    )
    if grouped_by_engine:
        for group in groups:
            if group["source"] == "codex" and group["event"] in (SCRIPT_REQUEST, SCRIPT_RECEIPT):
                codex_counts[group["event"]] += group["total_events"]
    comparable = grouped_by_engine and bool(codex_counts or coverage.get("observable_active_sessions"))
    request_coverage = event_coverage.get(SCRIPT_REQUEST) or {}
    return {
        "recorded_requests": events.get(SCRIPT_REQUEST, 0) if events is not None else request_coverage.get("total_events"),
        "recorded_receipts": events.get(SCRIPT_RECEIPT, 0) if events is not None else coverage.get("total_events"),
        "receipt_observable_active_sessions": coverage.get("observable_active_sessions"),
        "receipt_coverage_unknown_active_sessions": coverage.get("coverage_unknown_active_sessions"),
        "codex_recorded_requests": codex_counts[SCRIPT_REQUEST] if comparable else None,
        "codex_recorded_receipts": codex_counts[SCRIPT_RECEIPT] if comparable else None,
        "codex_event_count_difference": (
            codex_counts[SCRIPT_REQUEST] - codex_counts[SCRIPT_RECEIPT] if comparable else None
        ),
    }


def store_blind_spots(stores):
    gaps = []
    for store in stores:
        gap = {key: store.get(key) for key in ("source", "slot", "store_key", "coverage", "review_coverage",
                                              "coverage_unknown_active_sessions", "unknown_time_events",
                                              "omitted_metadata_rows", "review_oversized_user_sessions")}
        gap["capture_error_count"] = len(store.get("capture_errors") or {})
        if gap["coverage"] != "recorded_prefixes" or any(value for key, value in gap.items() if key not in {
            "source", "slot", "store_key", "coverage",
        }):
            gaps.append(gap)
    return gaps


def distill_candidates(data):
    if not isinstance(data, dict) or not isinstance(data.get("by_source"), dict) or any(
        not isinstance(stats, dict) for stats in data["by_source"].values()
    ):
        raise ValueError("Expected TraceMesh omni markers JSON with a by_source object.")
    sources = data["by_source"]
    review = data.get("review_misses") or {}
    backlog = missed_backlog(review.get("items") or [])
    return {
        "window": data.get("window"), "index_revision": data.get("index_revision"), "partial": data.get("partial"),
        "by_source": sources, "denominator_basis": data.get("denominator_basis"),
        "coverage_unknown": {
            "active_sessions": (data.get("summary") or {}).get("coverage_unknown_active_sessions"),
            "by_source": {source: stats.get("coverage_unknown_active_sessions") for source, stats in sources.items()},
            "store_gaps": store_blind_spots(data.get("stores") or []),
        },
        SCRIPT_RECEIPT: receipt_gap(data),
        "review_misses": {key: review.get(key) for key in ("preset", "counts", "confirmed_opportunities",
                                                            "disputed_opportunities")},
        "candidate_skill_count": len(backlog), "backlog": backlog[:5],
    }


def format_location(label, location):
    ref = location["raw_ref"]
    if ref.get("line_no") is not None:
        position = f"line {ref['line_no']}"
    elif ref.get("record_id"):
        position = f"record {ref['record_id']}"
    elif location.get("message_index") is not None:
        position = f"message {location['message_index']}"
    else:
        position = str(ref.get("json_pointer") or location.get("activity_ts_ms") or "unknown position")
    return f"{label} at {md_cell(position)}"


def distill_markdown(report):
    window = report["window"] or {}
    review = report["review_misses"]
    counts = review["counts"]
    lines = ["# Skill distillation backlog", ""]
    if window:
        lines.extend([f"Window [{md_cell(window.get('start'))}, {md_cell(window.get('end'))}) "
                      f"· timezone {md_cell(window.get('timezone'))}.", ""])
    lines.extend([
        "## Procedure", "",
        "1. Open a priority trajectory below and inspect the first request, reminder, and first recorded event where available.",
        "   Use the listed store and session with `python3 -m history_core omni messages --store-key \"$store_key\" "
        "--session \"$session_id\"`.",
        "2. Verify the historical trigger and current target path. Put the path up top, then write the shortest ordered "
        "procedure with a copyable command and an expected check result.",
        "3. Replay the procedure with cbc or mcode. Record time to first edit and the check result. "
        f"[Decompile to Learn]({DISTILL_PAPER})", "",
        "## Priority trajectories", "",
    ])
    if counts is not None:
        lines.extend([f"Studio review found {counts.get('expected_unseen', 0)} explicit requests without a recorded "
                      f"event, {counts.get('late', 0)} late, and {counts.get('unknown', 0)} unknown. "
                      f"Disputed opportunities recorded: {md_cell(review['disputed_opportunities'])}.", ""])
    else:
        lines.extend(["Studio review counts are unavailable in this snapshot.", ""])
    if not report["backlog"]:
        lines.extend(["No undisputed missed or late trajectories in the available review.", ""])
    for row in report["backlog"]:
        lines.extend([f"### {md_cell(row['skill'])}", "",
                      f"{row['expected_unseen']} explicit requests without recorded evidence, {row['late']} late.", ""])
        for trajectory in row["trajectories"]:
            locations = [format_location(label, trajectory[key]) for key, label in (
                ("first_request", "first request"), ("reminder", "reminder"), ("first_event", "first event"),
            ) if trajectory[key]]
            lines.append(f"- {md_cell(trajectory['status'])} · {md_cell(trajectory['source'])} · "
                         f"session {md_cell(trajectory['session_id'])} · store {md_cell(trajectory['store_key'])}"
                         + (f" · {', '.join(locations)}" if locations else ""))
        lines.append("")
    if report["candidate_skill_count"] > len(report["backlog"]):
        lines.extend([f"Showing the first {len(report['backlog'])} of {report['candidate_skill_count']} skill candidates.", ""])

    lines.extend([
        "## Recorded trigger rates by engine", "",
        "Rates use observable active sessions as the denominator. Coverage can vary by engine and event type.", "",
        "| Engine | Sessions with event | Observable active sessions | Rate | Active sessions with unknown coverage |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for source, stats in sorted(report["by_source"].items()):
        rate = stats.get("rate")
        cells = (source, stats.get("sessions_with_event"), stats.get("observable_active_sessions"),
                 f"{rate:.1%}" if rate is not None else None, stats.get("coverage_unknown_active_sessions"))
        lines.append("| " + " | ".join(map(md_cell, cells)) + " |")
    if not report["by_source"]:
        lines.extend(["", "No source statistics were available."])

    coverage = report["coverage_unknown"]
    gap = report[SCRIPT_RECEIPT]
    lines.extend(["", "## Coverage blind spots", "",
                  f"Active sessions with unknown coverage: {md_cell(coverage['active_sessions'])}."])
    if report["partial"]:
        lines.append("TraceMesh marked this snapshot partial.")
    if coverage["store_gaps"]:
        store_counts = Counter((row["source"], row["review_coverage"] or row["coverage"] or "unknown")
                               for row in coverage["store_gaps"])
        lines.extend(["", *[f"- {md_cell(source)} · {md_cell(status)} · {count} stores with gaps"
                            for (source, status), count in sorted(store_counts.items(), key=lambda pair: str(pair[0]))]])
    lines.extend([
        "", "## Script receipt gap", "",
        f"Recorded script requests: {md_cell(gap['recorded_requests'])}. "
        f"Recorded `skill_script_receipt` events: {md_cell(gap['recorded_receipts'])}.",
        f"Receipt capture currently covers recognized Codex calls. Observable receipt sessions: "
        f"{md_cell(gap['receipt_observable_active_sessions'])}. "
        f"Receipt coverage unknown: {md_cell(gap['receipt_coverage_unknown_active_sessions'])}.",
    ])
    if gap["codex_event_count_difference"] is not None:
        lines.append(f"Codex recorded {gap['codex_recorded_requests']} requests and {gap['codex_recorded_receipts']} "
                     f"receipts, a difference of {gap['codex_event_count_difference']}. "
                     "Determining the outcome of an individual request requires paired evidence.")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit-skills", help="Score first-level SKILL.md files")
    audit.add_argument("--skills-dir", type=Path, required=True)
    distill = commands.add_parser("distill-candidates", help="Build a backlog from TraceMesh marker evidence")
    distill.add_argument("--from", dest="start", metavar="ISO", help="Live window start, defaults to seven days before --to")
    distill.add_argument("--to", dest="end", metavar="ISO", help="Live window end, defaults to now in UTC")
    distill.add_argument("--markers-json", type=Path, metavar="FILE", help="Read a saved snapshot instead of querying TraceMesh")
    for command in (audit, distill):
        command.add_argument("--out-json", type=Path, help="Write the structured report to this file")
        command.add_argument("--out-md", type=Path, help="Write Markdown to this file (default is stdout if no output paths)")
    args = parser.parse_args(argv)

    try:
        outputs = [path.resolve() for path in (args.out_json, args.out_md) if path is not None]
        if len(set(outputs)) != len(outputs):
            raise ValueError("Use distinct paths for the Markdown and JSON reports.")
        if args.command == "audit-skills":
            report = audit_skills(args.skills_dir)
            render = audit_markdown
        else:
            if args.markers_json is not None and args.markers_json.resolve() in outputs:
                raise ValueError("Use report paths distinct from the input marker snapshot.")
            report = distill_candidates(load_markers(args.markers_json, args.start, args.end))
            render = distill_markdown
        if args.out_json is not None:
            args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.out_md is not None:
            args.out_md.write_text(render(report), encoding="utf-8")
        if not outputs:
            sys.stdout.write(render(report))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

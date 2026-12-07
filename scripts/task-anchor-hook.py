#!/usr/bin/env python3
"""Native hook stdin adapter; only a selected contract, never scan transcripts."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from history_core.task_guard import hook

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, choices=("codex", "claude"))
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("hook input too large")
        event = json.loads(data)
        if not isinstance(event, dict):
            raise ValueError("invalid hook event")
        result = hook(event, host=args.host, environ=os.environ)
    except (ValueError, UnicodeError, OSError, RecursionError):
        result = {"systemMessage": "TraceMesh hook input unavailable; guarded completion is not established."}
    print(json.dumps(result, ensure_ascii=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

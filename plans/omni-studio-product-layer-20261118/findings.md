# Findings — Omni Search & Studio Product Layer (2026-11-18)

## Root Causes of Search & Product Friction

1. **0-byte CodeBuddy JSONL Refresh Abort**:
   - `~/.codebuddy/projects/home-muqiao/01a1c44c-66fe-7e34-af48-3307e7c649d6.jsonl` was `0` bytes (created when a session exited before writing records).
   - `parse_codebuddy_session_file` returned `None`, causing `Indexer.maybe_update_index` to raise `ValueError: invalid_session_file` and roll back all 79 valid CodeBuddy sessions (`indexed_sessions=0`).
   - Fix: `include_file('codebuddy', path)` skips existing 0-byte regular files while preserving `invalid_session_file` on non-empty corrupted transcripts (`test_codebuddy.py:119`). Refreshing `~/.codebuddy/projects` immediately indexed 79 sessions in 1.59s.

2. **AccountMesh Multi-Slot Amnesia**:
   - `~/.gemini` is an AccountMesh symlink (`~/.agy-slots/576/gemini` with 13 sessions), hiding `~/.agy-slots/darring` (`309` Antigravity Desktop + `296` AGY CLI sessions = 605 sessions) and `weiyuyang147` (`4` sessions).
   - Fix: `discover_omni_stores` inspects `~/.cache/agenttracemesh/reader/machine-*` `reader_state` metadata, deduplicates identical `agy_source` targets, and exposes slot-labeled stores (`Antigravity [darring]`, `AGY CLI [darring]`, `Antigravity [576]`, etc.).

3. **Rigid Search Entry & Missing Product Layer**:
   - Existing `/workspace` required a non-empty literal `AND` keyword, used exact equality `cwd = ?` for project filter, and offered no zero-keyword browsing by deliverable density, no `|` OR queries, and no cross-slot session reader or WeChat content studio.
   - Fix: Added `history_core/omni.py`, CLI `python3 -m history_core omni`, HTTP `/api/reuse/{omni-stores,omni-search,omni-radar,omni-messages,wechat-studio}`, and Web `/studio` (`static/studio.html`, `static/studio.css`, `static/studio.js`) while keeping `/workspace` and all 891 Python + 10 JS tests green.

# Progress — Omni Search & Studio Product Layer (2026-11-18)

## Completed

1. **CodeBuddy 0-byte JSONL Resilience**:
   - Updated `history_core/providers.py` `include_file('codebuddy', path)` to skip 0-byte placeholder files while preserving `invalid_session_file` on corrupted non-empty transcripts.
   - Refreshed `~/.codebuddy/projects`: `79` real sessions indexed (`status=refreshed`, `1590 ms`).

2. **Cross-Source & Multi-Slot Omni Engine (`history_core/omni.py` + CLI `omni`)**:
   - Automatic discovery across all active reader caches, AccountMesh slots (`darring` 309+296, `576` 13, `weiyuyang147` 4), `zcode` (190), `opencode` (181), `mcode` (143), `codebuddy` (79), `codex`, `claude`, and optional preserved archive SQLite stores.
   - Supports zero-keyword browsing by deliverable score, `|` OR branches, `-exclude` terms, session ID matching, substring project filtering, cleaned Codex ambient titles, and redacted public-message inline drawer reads.

3. **Studio Product Layer (`/studio`) & Experience Vault (`data/experience_vault.json`)**:
   - Added `static/studio.html`, `static/studio.css`, `static/studio.js`, HTTP `/api/reuse/{omni-stores,omni-search,omni-radar,omni-messages,wechat-studio}`, and deferred initial Web scan (`defer_initial_refresh=not args.demo`) so `app.py` binds `:8787` promptly without blocking on 4.5GB transcripts.
   - Populated `data/experience_vault.json` with **93** deduplicated, schema-verified personal experience dossiers mined across all local stores.

4. **Verification**:
   - Python unit tests: `891` run, `OK (skipped=1)`.
   - JavaScript test suites: all `10/10` passed (`test_workspace.js`, `test_studio.js`, and all reader/audit/settings suites).
   - Knowledge status: `updated` (`Wiki/公众号个人经验全景素材库-20261118.md`, `Wiki/公众号内容生产系统.md`, `index.md`, `log.md`).

# Task Plan — Omni Search & Studio Product Layer (2026-11-18)

## Goal

Address user feedback on AgentTraceMesh search ergonomics and missing product layer while mining reusable personal engineering experiences for the daily 3-article WeChat workflow:

1. Tolerate uninitialized 0-byte CodeBuddy JSONL files during discovery/refresh without weakening corrupt-content `invalid_session_file` detection.
2. Add read-only multi-source, multi-slot (`~/.agy-slots/*`) and preserved-cache omni discovery and search (`history_core/omni.py` + `python3 -m history_core omni ...`), supporting empty-query browsing, `|` OR queries, `-exclude` terms, substring project filtering, role/topic filters, and deliverable-value ranking.
3. Add `/studio` (`static/studio.html`, `static/studio.css`, `static/studio.js`) and read-only `/api/reuse/omni-*` + `/api/reuse/wechat-studio` endpoints as the product layer above raw transcripts:
   - Multi-source & AccountMesh slot cockpit
   - Comfortable omni search + inline public-message session drawer (works across inactive slots and preserved caches)
   - AI Accomplishment Radar (grouped by project & deliverable density)
   - Daily 3-Slot WeChat Studio (Slot 1: Google/OpenAI/Claude updates; Slot 2: HN/GitHub breaking; Slot 3: Curated detailed Personal Experience Vault from TraceMesh)
4. Preserve all existing CLI, HTTP, demo-isolation, redaction, and `workspace.html` contracts and pass Python + JS test suites.

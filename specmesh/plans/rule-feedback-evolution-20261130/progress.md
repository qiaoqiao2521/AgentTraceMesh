# Progress

## Current

Phase 0–3 source implementation is pushed directly to both repositories' `main` branches. Status: **code delivered; tests not executed; not accepted**. The user will perform the consolidated verification.

- AgentTraceMesh `main`: `5d3229fd0fbba9ef6c1449fa9898ca8eb2e28cfc`
- SpecMesh `main`: `11c365bc7a0b36388888a8165a20e59bb3c2212a`
- ControlMesh/T3 unchanged.

## Delivered

- AgentTraceMesh: preserve bounded Skill markers and source locators in problem cases; capture an explicitly declared historical rule identity as `unverified_claim`; generate read-only cross-session recurrence candidates from saved cases; deduplicate repeated recordings by session/request anchor; exclude conflicting and partial packets.
- SpecMesh: validate candidate evidence and repository identity; check historical commit/blob/hash against current HEAD, index and working-tree bytes; require current Area Overlay and asserted Map binding; produce a review-only diff via the existing `propose_update()` API with `applied=false`.
- Added synthetic regression tests for identity validation, version separation, duplicate sessions, partial packets, stale hashes, wrong repository, untracked files, symlinks, staged changes and non-causal review state.
- No automatic rule-file writeback, no runtime release change, no ControlMesh change.

## Not verified

- The new tests have not been run in this session.
- No successful CI/check-run is visible for these implementation heads.
- No private transcript or local problem-case store was read; no real user recurrence candidate has been produced.
- No real rule patch has been generated or applied.
- User-machine installation and runtime behavior remain unverified.

## Verification commands

AgentTraceMesh:
```bash
TZ=UTC python -m pytest -q tests
```

SpecMesh:
```bash
python -m pytest -q
```

Run both from each repository root. Report failures as-is; do not weaken tests to obtain a green result.

## Acceptance boundary

This is a source handoff, not acceptance. Historical rule identity must remain unknown unless it was captured at the time and independently verified. Co-occurrence is not causation. TraceMesh emits candidates; SpecMesh verifies source binding and emits a diff; human review and explicit authorization are still required before any rule is changed.

# Handoff continuity: explicit state, checks and asset recovery

## Request

Current user authorization: “开工push吧 @GitHub”. This follows the reviewed proposal to strengthen uncertain-state handoff, scoped constraints and rationale, startup/done checks, and recoverable asset checkpoints.

## Goal

Extend the existing task anchor, task guard and bundled SpecMesh. Preserve the original requirement/criteria authority, the dependency-free runtime and old CLI behavior. Publish reviewed source to the existing `main` branch.

## Requirements

- Reuse `tracemesh.task-anchor.v1`; continuation data cannot replace its goal, scope, constraints or acceptance criteria.
- Keep unresolved work visible; an empty extraction is not evidence of verification.
- Bind startup and completion checks to selected assets, check definitions, environment identity and the current anchor.
- Provide an opt-in file checkpoint adapter with verified new-directory restore and compare-and-swap activation; never overwrite unrelated work.
- Keep hooks optional and private history read-only. Do not install hooks or modify a real media project as part of source delivery.

## Success Criteria

- Legacy anchors and bundled handoff schema remain compatible.
- Unknown/open-question and decision/rationale extraction keeps current source lines and hashes.
- Startup/finish reject missing, stale, failed or revision-mismatched evidence; completion continues to require existing task-guard review coverage.
- Selected binary files restore byte-for-byte into a new directory; corrupt/incomplete snapshots and stale concurrent activation are rejected.
- Regression tests and independent diff review pass; the resulting commit is pushed and its remote identity checked.

## Next Action

Source implementation, independent review and publication are complete; verified
commit identity and the inherited regression failure are recorded in `progress.md`.
Next, select a real Blender scene and native host for application acceptance.

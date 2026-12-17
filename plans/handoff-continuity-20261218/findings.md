# Findings

## Baseline

- Shared source: `qiaoqiao2521/AgentTraceMesh`, initial HEAD `3f434e1b69e308d95c4d58dbc39e7ddbaf2dc911`.
- SpecMesh is already bundled; the historical standalone repository is not a second development target.
- `task_anchor` already freezes the original request, criteria and scope. `task_guard` already observes Git changes and invalidates old review receipts.
- Bundled handoff v1 had uncertainty/decision fields, but missed explicit unverified/open-question and task-level rationale headings. Its `ready` state means consumable material, not task acceptance.
- SpecMesh document snapshots are bounded read observations; they cannot restore large binary assets.

## Decisions and Rationale

- Keep existing anchor and handoff schemas. A continuation plan is a selected execution recipe bound to the anchor, not another authority for goals or criteria.
- Keep file recovery in an explicit adapter. Restore only to a new directory and publish a reference using compare-and-swap; source readers must not overwrite user assets.
- Check success means the selected check process returned its configured result on a stable input revision. Human/visual acceptance and reviewer authenticity remain separate.

## Still Unverified

- Real Blender 2–3 second difficult-shot and native-host resume/compact validation need a selected media project and its runtime. Synthetic binary fixtures do not establish visual quality or production recovery.
- No personal Obsidian knowledge-workflow configuration is available in this workspace; knowledge synchronization remains pending with the project maintainer.

## Regression Environment and Existing Failure

- The root suite's date-filter fixture uses UTC midnight, while an unspecified host
  timezone is used for date-only API bounds. Both the untouched baseline and the
  current tree fail that fixture under the workspace's default Pacific timezone and
  pass with `TZ=UTC`, matching the existing CI configuration. Date behavior and test
  assertions were not changed for this task.
- Isolated bundled SpecMesh has the same pre-existing failure at the source baseline
  and current tree: `RealTaskFocusTests.test_five_real_tasks_locate_context_implementation_and_tests`,
  for `change global and focus token budgets`, omits `code://.specmesh/context.md`.
  The current substring ranking matches the ordinary query word `and` against
  `handoff`, and the configuration bundle does not fit the remaining view budget.
  Identical selected-node ordering was reproduced in separate standalone Git
  repositories. No Map ranking change or weaker assertion was included in this
  handoff task. The all-green SpecMesh regression gate remains open on that existing
  defect; the new handoff tests pass.

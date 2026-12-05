# Rule feedback review

`review_rule_feedback.py` is an optional, read-only SpecMesh source-bound review tool for `history.rule-feedback.v1` candidates.

It requires an explicit candidate ID, repository root, `spec://` identity and current `area:` binding:

```bash
python3 scripts/review_rule_feedback.py \
  --candidate /path/to/rule-feedback.json \
  --candidate-id rf-... \
  --repo-root /path/to/target-repository \
  --spec-uri spec://deployment \
  --area area:deployment
```

The tool independently checks:

- GitHub `origin` identity against the candidate repository;
- the full historical commit and its regular-file blob;
- SHA-256 of the file at that historical revision;
- the current `HEAD`, index and working-tree bytes (all must still match the claimed content);
- an asserted Map relation from the selected spec to the rule file and a `current` Area Overlay state.

Missing, stale, ambiguous, generated, untracked, symlink, conflicting, partial or unbound sources fail closed. A partial TraceMesh packet cannot be promoted into a review result. The candidate remains unverified as to causality and rule effectiveness.

To preview a replacement authored separately, add `--new-content /path/to/revised-SKILL.md`. SpecMesh uses the existing `SpecMeshService.propose_update()` and returns a unified diff with `applied=false`. It never writes the target file, changes `SPEC.md`, promotes the candidate or updates a release.

# Verification

- The integrated CLI passed 72 focused Python tests including the new synthetic cases and 10 Node test files.
- A separate 16-case isolated run covered both directions, corrupt or missing records, Codex terminal resume, and OpenCode import/export in separate processes. An offline scripted provider exercised OpenCode read/edit on a disposable file and an independent assertion changed from failing to passing.
- This environment denied local TCP listening. The OpenCode test used the installed handlers via in-process transport. Its ordinary service and terminal remain unverified here. No live model, personal history or production profile was used.
- Knowledge workflow is recorded in the repository documentation. External notes are pending with the maintainer if a local installation is adopted.

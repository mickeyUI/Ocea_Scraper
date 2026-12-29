# Repository Guidelines

## Git workflow — auto-commit

- **Commit automatically whenever there is a natural checkpoint** (a feature, fix, refactor, or docs change is complete and verified). Do not stop to ask for permission to commit.
- Commit like a professional:
  - Stage only files relevant to the change; never mix unrelated changes or runtime data into a feature commit.
  - Use Conventional Commit style subjects: `feat(scope): ...`, `fix(scope): ...`, `refactor(scope): ...`, `docs: ...`, `chore: ...`.
  - Write a clear subject line and a short body describing what changed and why (and how it was verified, when useful).
  - Never commit secrets or local configuration (`.env`, API keys, service-account JSON, credentials).
  - Keep runtime state files (e.g. `unprocessed.json`, `editor_audit.jsonl`, lock files) in their own `chore(data): ...` commit when they change, not bundled with code changes.
  - Do not rewrite or force-push shared history; do not commit unless tests/verification for the touched code passed.

# AGENTS.md

Instructions for AI coding agents (Claude Code, Copilot, Codex, Cursor and others) and for people
working in this repository. `CLAUDE.md` points here, so this is the single source of truth.

## Purpose

Lets each CI team replace the personal access tokens (PATs) its GitHub Actions workflows use to
read private repositories with the team's own read-only GitHub App. A composite action gets a
one-hour token per job; an onboarding script creates and installs the app and stores its key.
Overview: [README](README.md). User guide: [QUICK_START](QUICK_START.md). Why it's built this way:
[docs/architecture.md](docs/architecture.md).

## Before you start

1. Read [docs/dev/STATUS.md](docs/dev/STATUS.md) for current state, decisions, and gotchas.
2. Update it before you stop or when a unit of work is done.

## Layout

| Path | Purpose |
|---|---|
| `action.yml` | Composite action: validate inputs, mint a Contents-read token for listed repos, verify scope, configure git |
| `scripts/onboard.py` | Creates a team's app (manifest flow), stores its key and variables, guides installation, opens a check PR |
| `scripts/validate_inputs.py`, `scripts/verify_scope.py` | Steps the action runs |
| `scripts/check.py` | Offline checks: unit tests, Markdown links, SHA pins, action guardrails |
| `tests/` | Unit tests (standard library `unittest`) |
| `examples/` | Token check workflow (also rendered by `onboard.py`) and a CI example |
| `.github/workflows/` | `ci.yml` (3-OS offline checks and lint), `action-self-test.yml` (live action test), `release.yml` (tag → release) |
| `docs/architecture.md` | Design decisions and their reasoning |
| `docs/security.md` | Security model, residual risk, rotation, incident and removal steps |
| `docs/write-access.md` | Separate write app (`--write`) for CI that changes other repositories |
| `docs/using-with-ai.md` | Prompts and workflow for adapting this repo with an AI agent |
| `docs/dev/STATUS.md` | Current state, decisions and gotchas for maintainers and agents |
| `llms.txt` | Index of the documentation for LLM tools |

## Commands

Python 3.10+, standard library only; no install step. On Windows use `python` instead of `python3`.

```bash
python3 scripts/check.py                  # all offline checks; must pass before a PR
python3 -m unittest discover -s tests -v  # unit tests only
ruff check scripts tests                  # lint (config: ruff.toml)
actionlint                                # for workflow changes
python3 scripts/onboard.py --help         # onboarding options; --dry-run changes nothing
```

`scripts/onboard.py` is interactive (browser and prompts) and creates real GitHub Apps. **Never run
it from automation or from an agent without the user's explicit go-ahead.** Unit tests replace its
`gh` and API calls with fakes; follow that pattern.

## Invariants: never break these

- The action requests **Contents read only**. `scripts/check.py` enforces it.
- Keys and tokens are never printed, logged, written to disk, or passed as command-line arguments.
  Secrets go to `gh` on stdin. The app JWT is signed in memory (`rs256_sign`); a test fails if
  signing starts a subprocess.
- `onboard.py` never overwrites existing secrets, variables or environments.
- Write apps (`--write`) are separate apps. Only permissions in `WRITE_PERMISSIONS` may be granted,
  never workflows, administration, secrets or members, and their key goes only into a
  default-branch-only environment.
- Every GitHub Action is pinned to a full 40-character commit SHA with a version comment.
- No `pull_request_target` and no `secrets: inherit` in workflows.
- No third-party Python dependencies in the scripts or tests.
- Example names in docs are obviously fake (`acme`, `example-team`, `ci_repo_example`,
  `repo_example_1`) so nobody runs them as-is.

## Conventions

- Work on a branch and open a PR; `scripts/check.py` must pass on Linux, macOS and Windows.
- Every local Markdown link must resolve (checked by `scripts/check.py`).
- Write for engineers who have never created a GitHub App: say what happened, why, and the next step.
- Error messages from `onboard.py` say what to fix and who can fix it.
- Formatting per [.editorconfig](.editorconfig): UTF-8, LF, 2-space indent, 4 for Python. Read and
  write text files with `encoding='utf-8'`.
- Releases and maintenance: see [CONTRIBUTING](CONTRIBUTING.md).

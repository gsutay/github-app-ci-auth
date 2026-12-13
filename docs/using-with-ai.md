# Using this repository with an AI coding agent

This project was built with an AI coding agent as a pair programmer, and its documentation is
written so your agent can get full context quickly. This page explains how to do that safely.

## What your agent should read

| File | Why |
|---|---|
| [AGENTS.md](../AGENTS.md) | Commands, layout, conventions and the invariants that must never break. `CLAUDE.md` points here too. |
| [docs/dev/STATUS.md](dev/STATUS.md) | Current state, past decisions and their reasons, gotchas |
| [docs/architecture.md](architecture.md) | Why each component is built the way it is |
| [docs/security.md](security.md) | Security model and accepted risks; any change must keep it true |
| [llms.txt](../llms.txt) | Index of every document, for tools that look for it |

Most agents (Claude Code, GitHub Copilot, OpenAI Codex, Cursor) read `AGENTS.md` or `CLAUDE.md`
automatically when you open the repository.

## Ground rules for agents

- **Let the agent read, test and edit freely. Don't let it run `scripts/onboard.py` unattended.**
  The script creates real GitHub Apps and stores real secrets. Run it yourself, ideally with
  `--dry-run` first.
- **Never paste keys, tokens or `.pem` files into a chat.** The tools are designed so nobody needs
  to see a key.
- Ask the agent to run `python3 scripts/check.py` before it proposes a change. It needs no network
  or credentials.

## Prompts that work well

Understand it:

> Read AGENTS.md, docs/architecture.md and docs/security.md. Explain in plain terms how a CI job
> gets a token, what a leaked private key could do, and which controls limit it.

Assess fit for your organization:

> Here is our CI workflow (pasted below, secrets removed). List every place it uses a PAT, which
> pattern in QUICK_START.md step 4 replaces each one, and anything the read-only app can't replace.

Adapt it:

> We only allow actions from inside our organization. Walk me through mirroring this repository
> and using `--action-repo`, and what to tell our Actions policy admins.

> Add a new allowed write permission `issues` to `WRITE_PERMISSIONS`. Follow AGENTS.md, add tests,
> update docs/write-access.md and docs/security.md, and run scripts/check.py.

Review it:

> Act as a security reviewer. Read action.yml and scripts/. Look for ways a token or key could end
> up in logs, on disk, or with broader scope than requested. Cite file and line for each finding.

## How the docs are structured for agents

- **One source of truth per topic.** Commands live in AGENTS.md; decisions in STATUS.md; the threat
  model in security.md. Other files link to them instead of repeating them.
- **Invariants are explicit and enforced.** Each rule in AGENTS.md that matters for security is
  backed by `scripts/check.py` or a unit test, so an agent's mistake fails fast.
- **Decisions include their reasons**, so an agent doesn't "simplify" away something deliberate,
  for example the separate write app or the pure-Python JWT signing.

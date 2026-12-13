# github-app-ci-auth

**Replace the personal access tokens (PATs) in your GitHub Actions CI with per-team, read-only GitHub Apps. One command to set up, one workflow step to use.**

[![CI](https://github.com/gsutay/github-app-ci-auth/actions/workflows/ci.yml/badge.svg)](https://github.com/gsutay/github-app-ci-auth/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/gsutay/github-app-ci-auth?sort=semver)](https://github.com/gsutay/github-app-ci-auth/releases)
[![License: MIT](https://img.shields.io/github/license/gsutay/github-app-ci-auth)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-standard%20library%20only-brightgreen)
![Linux | macOS | Windows](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey)
[![Stars](https://img.shields.io/github/stars/gsutay/github-app-ci-auth?style=social)](https://github.com/gsutay/github-app-ci-auth/stargazers)
[![Forks](https://img.shields.io/github/forks/gsutay/github-app-ci-auth?style=social)](https://github.com/gsutay/github-app-ci-auth/network/members)
[![clones](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/gsutay/repo-stats/main/badges/github-app-ci-auth-clones.json)](https://github.com/gsutay/repo-stats)
[![views](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/gsutay/repo-stats/main/badges/github-app-ci-auth-views.json)](https://github.com/gsutay/repo-stats)

> **In production:** I designed and built this toolkit as the PAT-replacement path for
> a large GitHub Enterprise Cloud (GHEC) enterprise that supports five major products, on-premises
> and SaaS, plus many open-source projects. Its CI teams onboarded themselves with it,
> using read apps for private dependencies and separate write apps for cross-repository automation.
> This public version is generalized for any GitHub organization, on GHEC or github.com.

## The problem

Most CI pipelines that read private repositories do it with a PAT stored as a secret. PATs are
long-lived, tied to a person, usually far broader than CI needs, and often grant write access.

| | Personal access token | Team GitHub App (this project) |
|---|---|---|
| Lifetime | Long-lived, often never rotated | **One hour**, revoked when the job ends |
| Access | Everything its owner can reach, often with write | **Read-only**, only the repositories you choose |
| Tied to a person | Yes: breaks when they leave, acts as them | **No**: owned by the organization |
| Blast radius of a leak | The owner's whole account | One team's selected repositories, read-only |
| Setup effort | Copy a token into a secret | One command (`scripts/onboard.py`), about 30 minutes end to end |

Your builds don't change: `git clone`, Go modules, npm, pip, submodules and Docker builds keep working.

## How it works

```mermaid
sequenceDiagram
    autonumber
    participant Job as CI job (GitHub Actions)
    participant Action as github-app-ci-auth action
    participant GH as GitHub API
    Job->>Action: client-id, private key (secret), repository list
    Action->>Action: validate inputs (same org, plain names, ≤100 repos)
    Action->>GH: mint installation token: Contents READ, listed repos only
    GH-->>Action: 1-hour token
    Action->>GH: verify token scope == requested repos (fail closed)
    Action->>Job: configure git credential helper (token never written to config)
    Job->>GH: git clone / go mod / npm / pip / docker build (read-only)
    Note over Job,GH: Job ends → token revoked
```

Two pieces:

1. **`scripts/onboard.py`**: an interactive, standard-library-only Python script that creates a
   team's GitHub App through GitHub's [manifest flow](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest),
   installs it on only the selected repositories, and stores the key as a CI secret **straight from
   memory**. Nobody ever downloads or sees the key.
2. **`action.yml`**: a composite action that turns the key into a one-hour, read-only token for
   exactly the listed repositories, verifies the scope, and sets up git.

## Security design highlights

- **Least privilege by construction.** The action can only request `contents: read`. The offline
  check (`scripts/check.py`) fails the build if anyone widens it.
- **Fail-closed scope verification.** After minting, the action lists what the token can actually
  reach and fails the job if it differs from what was requested, in either direction.
- **The key never touches disk.** The manifest flow returns the key to the script, which pipes it
  into `gh secret set` on stdin. The app JWT is signed in memory with a standard-library RS256
  implementation (with RSA blinding), so there is no temp file and no `openssl` child process.
- **Never overwrites.** Secret and variable names are derived from the app's unique slug, and the
  script refuses to run if any of those names already exists anywhere a workflow could see it.
- **Write access is a separate app.** Write apps get only named permissions (never `workflows`,
  `administration`, `secrets` or `members`), and their key lives in a GitHub environment that only
  the default branch can use, so pull-request builds can never reach it.
- **Supply chain hygiene.** Every action is pinned to a full commit SHA; CI rejects unpinned
  references, `pull_request_target`, and `secrets: inherit`.
- **Preflight before any change.** `--dry-run` checks access, repository visibility, Actions
  policies (including "allow selected actions" patterns), name collisions and Python's own TLS
  trust, then tells you exactly who can fix each blocker.

Full threat model, residual risk and incident runbook: **[docs/security.md](docs/security.md)**.

## Quick start

**[QUICK_START.md](QUICK_START.md)** walks you through it in about 30 minutes: create your team's app,
see a green check proving it works, swap it into your workflow, and delete the PAT.

```bash
gh repo clone gsutay/github-app-ci-auth && cd github-app-ci-auth
python3 scripts/onboard.py --org acme --team example-team \
  --ci-repo ci_repo_example --repo repo_example_1 --repo repo_example_2 --dry-run
```

Then add one step to your workflow (the script prints it with your names and the exact SHA):

```yaml
steps:
  - uses: actions/checkout@<sha>
    with:
      persist-credentials: false          # otherwise checkout's token wins over the app token
  - name: Get read token
    id: app
    uses: gsutay/github-app-ci-auth@<sha> # v1.2.0
    with:
      client-id: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID }}
      private-key: ${{ secrets.ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY }}
      repositories: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_REPOS }}
  - run: git clone https://github.com/acme/repo_example_1   # just works
```

You need the organization owner or **GitHub App manager** role, admin access to your CI
repository, and the GitHub CLI plus Python 3.10+ on Linux, macOS or Windows.

CI that must *change* another repository (open pull requests, start workflow runs) uses a separate
write app: **[docs/write-access.md](docs/write-access.md)**.

**Enterprise with an allow-list of actions?** Allow `gsutay/github-app-ci-auth@*`, or mirror this
repository into your organization and pass `--action-repo your-org/github-app-ci-auth`.

## What's in this repository

| Path | What it is |
|---|---|
| [QUICK_START.md](QUICK_START.md) | Step-by-step guide, with before/after examples for every common PAT pattern |
| [action.yml](action.yml) | The composite action your workflow uses |
| [scripts/onboard.py](scripts/onboard.py) | Creates and installs a team's app and stores its key (read or `--write`) |
| [scripts/validate_inputs.py](scripts/validate_inputs.py), [scripts/verify_scope.py](scripts/verify_scope.py) | Steps the action runs |
| [scripts/check.py](scripts/check.py) | Offline guardrails: unit tests, Markdown links, SHA pins, action permissions |
| [tests/](tests/) | Unit tests (standard library `unittest`), run on Linux, macOS and Windows in CI |
| [examples/](examples/) | A token-check workflow and a full CI example |
| [docs/architecture.md](docs/architecture.md) | Design decisions and the reasoning behind them |
| [docs/security.md](docs/security.md) | Security model, residual risk, key rotation, incident response |
| [docs/write-access.md](docs/write-access.md) | Write apps for CI that changes other repositories |
| [docs/using-with-ai.md](docs/using-with-ai.md) | How to explore, adapt and extend this repo with an AI coding agent |
| [AGENTS.md](AGENTS.md) | Instructions for AI coding agents (also read via [CLAUDE.md](CLAUDE.md)) |

## Built with AI, documented for AI

I built this with an AI coding agent as a pair programmer, and wrote the docs so your agent can pick
it up just as quickly. [AGENTS.md](AGENTS.md) gives any agent the commands, conventions and
invariants it must not break. [docs/dev/STATUS.md](docs/dev/STATUS.md) records decisions and
gotchas. [llms.txt](llms.txt) is an index of every document. Clone it, point your agent at
`AGENTS.md`, and ask it to adapt the tool to your organization. Ready-made prompts are in
[docs/using-with-ai.md](docs/using-with-ai.md).

## Usage

Stars, forks and release downloads are shown live in the badges above. Clone and view traffic
(which GitHub keeps for only 14 days) is archived daily in **[gsutay/repo-stats](https://github.com/gsutay/repo-stats)**.

If this saved you from a PAT, a ⭐ helps others find it.

## Related projects

- **[gh-cli-oauth-setup](https://github.com/gsutay/gh-cli-oauth-setup)**: the same idea for people
  instead of CI. It sets up GitHub CLI with expiring OAuth tokens in the OS keyring, so no developer
  needs a PAT.
- **[detect-secrets-enterprise](https://github.com/gsutay/detect-secrets-enterprise)**: roll out
  secret scanning with detect-secrets across an enterprise: a hash-locked developer setup for Linux,
  macOS and Windows, plus the phased rollout playbook.

## Contributing, security and license

- Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
- Found a vulnerability? Please report it privately: [SECURITY.md](SECURITY.md).
- [MIT License](LICENSE) © Gene Sutay

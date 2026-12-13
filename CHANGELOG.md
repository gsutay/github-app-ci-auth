# Changelog

All notable changes. Versions follow [Semantic Versioning](https://semver.org/). Releases before
v1.2.0 were made inside a private GitHub Enterprise Cloud enterprise; v1.2.0 is the first public
release.

## Unreleased

## v1.2.0: first public release

The action's behavior is unchanged; workflows pinned to earlier versions keep working.

- **Public action:** published as `gsutay/github-app-ci-auth` under the MIT license. Any repository
  whose organization allows the action can use it, public repositories included.
- **`--action-repo OWNER/REPO`:** point the onboarding script at an internal mirror, for enterprises
  that only allow actions from inside their organization. The check workflows it writes pin the mirror.
- **Allowed-actions policy check:** the dry run now also checks that the organization's and CI
  repository's "allow selected actions" patterns allow the shared action itself, not only
  `actions/create-github-app-token`, and says which pattern to add.
- **Windows support for the onboarding script:** the app JWT is now signed in memory with a
  standard-library RS256 implementation (with RSA blinding and a signature self-check) instead of
  passing the key to `openssl` through `/dev/fd`, which only worked on Linux and macOS. `openssl`
  is no longer a prerequisite. Text files and `gh` output are read as UTF-8, and console output
  can't crash on non-ASCII characters.
- **CI:** offline checks run on Linux, macOS and Windows with Python 3.10 and 3.13; `ruff` and
  `actionlint` lint every change; tagged releases are published by a workflow.
- **Docs:** README for new readers, [architecture](docs/architecture.md),
  [using this repo with AI agents](docs/using-with-ai.md), `CLAUDE.md`, `llms.txt`, a supply-chain
  section in the security model, and a private vulnerability reporting policy.
- **Tests:** 23 → 29, including key parsing (PKCS#1 and PKCS#8), proof that signing uses no
  subprocess or file, and policy and visibility checks for the shared action.

## v1.1.0

Adds write access for CI that changes other repositories. The action is unchanged; workflows pinned to v1.0.0 keep working.

- **Write apps (`--write`):** `onboard.py --write contents,pull-requests` (or `actions`) creates a separate `<org>-<team>-ci-write` app.
  - Only the named permissions; workflows, administration, secrets and members are never granted.
  - Installed only on the target repositories. Extra repositories picked on the install page need an explicit yes.
  - The key goes into an environment only the CI repository's default branch can use, so pull-request builds can't reach it.
  - Guide: `docs/write-access.md`, linked from the README and the start of the Quick Start.
- **Several organizations:** the action could be used from any organization in the enterprise. The dry run says so before anything is created if it isn't allowed.
- **Onboarding script:** the login check no longer stops with "gh is not logged in" when another saved gh account or host has a problem. It checks github.com directly and names an overriding `GH_TOKEN`, `GITHUB_TOKEN` or `GH_HOST`. The dry run checks that Python itself can reach GitHub over HTTPS (Python from python.org on macOS trusts no certificates until its "Install Certificates" step runs).
- **Docs:**
  - The Quick Start defines CI repositories (any repository whose own workflows read other private repositories), shows several in one run, and covers adding repositories later.
  - Examples use obviously made-up names (`example-team`, `ci_repo_example`, `repo_example_1`).
  - `docs/security.md` covers granting the App manager role only for setup, write-app controls, and the repository's rulesets.

## v1.0.0

Replaces the v0.1 pilot with a self-service path for CI teams.

- **Shared action (`action.yml`):** add one step to a workflow to get a one-hour token. It is fixed to read-only access, limited to the listed repositories in the same organization, and has its scope verified. Git is set up so clones and dependency fetches work unchanged.
- **Onboarding script (`scripts/onboard.py`):** one command creates and installs a team's app.
  - Checks every known blocker first.
  - Stores the key without writing it to disk.
  - Names settings after the app, and never overwrites existing settings.
  - Opens a check PR that proves the app works.
- **Quick Start:** a step-by-step guide with before/after examples for replacing a PAT.
- **Security doc:** `docs/security.md` replaces the pilot's security, operations, and setup documents.

## v0.1.0-pilot

- Pilot: manually dispatched, protected-environment workflow fetching one dependency in Docker with a scoped installation token.

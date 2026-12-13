# Development status

Current state, decisions and gotchas for whoever works on this repository next, person or AI
agent. Read before starting; update before stopping. History lives in Git and the
[CHANGELOG](../../CHANGELOG.md); keep this file current, not chronological.

## Current state

- **v1.2.0 is the first public release.** The action is unchanged since v1.0.0; v1.2.0 generalizes
  the onboarding script for any organization, adds Windows support and `--action-repo`, and adds
  3-OS CI.
- **Production history (before going public):** used inside a large GitHub Enterprise Cloud
  enterprise (five major products, on-premises and SaaS, plus many open-source projects) as the
  self-service PAT replacement for its CI teams. Verified live there:
  - the manifest flow works, and the key is stored without touching disk
  - tokens are narrowed to the listed repositories and revoked at job end, with no token values in logs
  - setting names are derived from the app name, and the never-overwrite check works
  - a script-opened check PR passes
  - write apps: a default-branch run opened a PR in the target as the app, the token couldn't
    write outside its repositories, and a run from another branch was refused by the environment
    before any step ran
- **Not yet verified live after going public:** the Windows signing path against GitHub's API (it
  is verified offline against openssl in CI), and the public action used from another organization.

## Decisions

- **Who sets it up:** each team, with the organization owner or GitHub App manager role, by running
  `scripts/onboard.py`. One app per team (or per group of CI repositories that read very different
  repositories).
- **Where the read key lives:** a repository secret, not an environment (required reviewers would
  block PR builds). Same-repository PR builds can use it; fork PRs never receive it. Accepted risk:
  repository writers and code running in CI could copy the key; the damage is limited to that
  team's installation, read-only. Strictly better than the PATs it replaces.
- **Setting names:** derived from the app's actual slug, e.g. `acme-example-team-ci-read` →
  `ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY`, `_CLIENT_ID`, `_REPOS`. App names are unique across
  GitHub (GitHub may rename a new app to `...-2`), so names can't collide with another app's. The
  script refuses to start if any name exists as a repository, environment, or shared organization
  setting, and never overwrites. A `--replace` option was removed on purpose: generic names such as
  `GH_APP_PRIVATE_KEY` are often already used for other apps.
- **Repository list:** the install page is the source of truth; the script syncs `_REPOS` to it.
- **Write access is a separate app, never write on the read app.** Any key of an app can mint tokens
  with all of the app's permissions on its whole installation. The read key must reach PR builds; a
  write key must not. So write apps keep their key in a default-branch-only environment and are
  installed only on write targets.
- **JWT signing in pure Python (v1.2.0).** OpenSSL can't read a signing key from stdin on Windows,
  and writing the key to a temporary file would break the "never on disk" guarantee. RS256 is
  short and fully specified (RFC 8017 §8.2), so the script signs in memory with RSA blinding and
  verifies each signature with the public exponent before use. Tests cross-check against openssl.
- **Public action plus `--action-repo`:** the default is the public repository; enterprises that
  only allow internal actions mirror it and point the script at the mirror.
- **Versions:** tag a release only when `action.yml` or its scripts change, or for a feature set
  worth announcing. Script and doc fixes reach users through `git pull`.
- **Example names in docs:** obviously fake (`acme`, `example-team`, `ci_repo_example`,
  `repo_example_1`). Realistic names were run as-is by engineers.

## Roadmap

- **Central token service:** an OIDC-authenticated service issues tokens to CI jobs, so keys leave
  team repositories. Teams' workflows stay the same because the action hides how the token is obtained.
- **Jenkins and on-premises CI:** installation tokens are fixed at one hour, so this is about
  refreshing tokens during long builds, not a longer expiry.
- **An issue form for onboarding requests** (team, CI repository, repositories to read), for
  organizations where a platform team runs the script on behalf of others.
- **GitHub Marketplace listing** for the action.

## Gotchas

- `gh auth status` fails if any saved account or host is broken, even when the github.com login
  works. `onboard.py` checks the login with `gh api user --hostname github.com` instead.
- Python from python.org on macOS trusts no HTTPS certificates until "Install Certificates" is run.
  `gh` still works, so the preflight tests Python's own connection too.
- `scripts/check.py` fails on any broken local Markdown link, including in this file, and on any
  private-key PEM header in a tracked file. Tests build fake PEM headers at run time for that reason.
- Action references must be full commit SHAs. The only exceptions: `./` in the self-test, and
  `@<sha>` placeholders in `examples/`.
- `scripts/onboard.py` is interactive; run it in a normal terminal, not from automation.
- `ACTION_VERSION` in `scripts/onboard.py` names the release tag. The script resolves it to a commit
  at run time; if the tag is missing, it won't open check PRs (see CONTRIBUTING → Releasing).
- GitHub has no API to create app keys or delete apps. Rotation and app deletion are browser steps
  (see `docs/security.md`).
- Callers must check out with `persist-credentials: false`. Otherwise checkout's own token takes
  precedence over the app token for github.com fetches inside the checkout.
- Maintainers can't approve their own PRs; with a single maintainer, merge with the ruleset's
  admin bypass.

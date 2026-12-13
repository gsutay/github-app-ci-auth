# Contributing

Thanks for helping. Teams adopting the tool should start with the [Quick Start](QUICK_START.md);
this page is for changes to the tool itself. AI coding agents: read [AGENTS.md](AGENTS.md) first.

## Making changes

1. Fork, branch, and open a pull request. Explain the change and any effect on access or credentials.
2. Run the offline checks: `python3 scripts/check.py` (on Windows: `python scripts\check.py`).
   They need no credentials and no network.
3. Lint: `ruff check scripts tests` and, for workflow changes, `actionlint`. Pinned versions are in
   [.github/workflows/ci.yml](.github/workflows/ci.yml).
4. CI runs the checks on Linux, macOS and Windows with Python 3.10 and 3.13. The **Action self-test**
   workflow also runs the action against a real test app when the repository has one configured.
5. Keep the security guarantees in [docs/security.md](docs/security.md) intact. In particular:
   - the action requests Contents read only
   - the onboarding script never writes keys to disk and never overwrites settings
   - write apps never get `workflows`, `administration`, `secrets` or `members`

   Update that document when the model changes.
6. Keep action references pinned to full commit SHAs. Dependabot PRs are proposals: review the
   upstream changes before merging.

Never commit credentials or private source.

## Releasing (maintainers)

Teams pin the action by the full commit SHA of a release tag, with the version as a comment
(`@<sha> # v1.2.0`). The onboarding script looks up the tag's commit at run time, so the workflows
it writes always pin exactly the tagged commit.

1. In one PR: set `ACTION_VERSION` in `scripts/onboard.py` to the new version, and move the
   CHANGELOG's "Unreleased" entries under that version.
2. Merge it. Confirm CI passes on `main`.
3. Tag the merge commit and push the tag. The [release workflow](.github/workflows/release.yml)
   publishes the GitHub release with that version's CHANGELOG section as its notes:
   ```bash
   git tag -a vX.Y.Z <merge-sha> -m "vX.Y.Z" && git push origin vX.Y.Z
   ```
4. Check it: `python3 scripts/onboard.py ... --dry-run` should not warn that it can't find the release.

Teams on an older release keep working. To upgrade, they change the `uses:` line to the new
release's SHA (Dependabot does this for them).

## Repository settings this depends on

- **Rulesets:** `main` needs a pull request and the CI checks; `v*` tags can be created only by
  maintainers and never moved or deleted, so a released version always means the same code.
- **Private vulnerability reporting** is on (Settings → Code security), for [SECURITY.md](SECURITY.md).
- **The self-test app (optional):** a read app for this repository, stored under fixed names:
  variables `SELF_TEST_CLIENT_ID` and `SELF_TEST_REPOS`, secret `SELF_TEST_PRIVATE_KEY`. Without
  them, the self-test job is skipped. The workflow names the secret literally on purpose: a
  computed name (`secrets[...]`) makes GitHub expose every repository secret to the runner.

## License

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).

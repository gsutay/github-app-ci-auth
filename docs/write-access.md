# Write access: a separate app for CI that changes other repositories

Use this when CI in one repository must **change another repository**, for example:
- open pull requests in a deployment or config repository
- start a workflow run in another repository

For reading private repositories, use the read-only app from the [Quick Start](../QUICK_START.md) instead. For writes to the *same* repository, the built-in `GITHUB_TOKEN` with a `permissions:` block is usually enough, and needs no app.

## How it differs from the read app

| | Read app | Write app |
|---|---|---|
| Name | `<org>-<team>-ci-read` | `<org>-<team>-ci-write` |
| Permissions | Contents read | Only the writes you name: `contents`, `pull-requests`, `actions` |
| Installed on | The repositories CI reads | Only the repositories CI writes to |
| Key stored in | A repository secret, so pull-request builds can read | A GitHub **environment** that only the default branch can use |
| Pull-request builds | Can use it | **Can't** use it |
| Workflow step | The shared action in this repository | `actions/create-github-app-token`, pinned by SHA |

They are separate apps on purpose. The read app's key is available to pull-request builds, so anyone who can push a branch can use it. That's acceptable for reading, but not for writing. Your read setup doesn't change.

## Set it up

Same prerequisites as the [Quick Start](../QUICK_START.md#before-you-start). Dry run first:

```bash
python3 scripts/onboard.py --org acme --team example-team --write contents,pull-requests \
  --ci-repo ci_repo_example --repo repo_example_1 --dry-run
```

- `--write`: the permissions the app needs. Common combinations:
  - open pull requests in another repository: `contents,pull-requests`
  - start workflow runs in another repository: `actions`
- `--ci-repo`: the repository whose workflow does the writing. The key is stored there.
- `--repo`: each repository CI writes to. Select **only these** on the install page; every repository in the installation can be written to. If you select others, the script asks you to confirm or deselect them.

The repository names here are examples; use yours.

Then run it without `--dry-run`. The script:
1. creates the app with exactly those permissions
2. creates an environment named after the app in each CI repository, usable only by its default branch, and stores the key there
3. opens the install page, then checks what was installed

There's no check pull request: a pull-request build can't reach the key, by design.

## Use it in a workflow

The script prints this step with your names. Put it in a job that runs on the default branch:

```yaml
jobs:
  open-pr:
    if: github.ref == format('refs/heads/{0}', github.event.repository.default_branch)
    runs-on: ubuntu-latest
    environment: acme-example-team-ci-write      # the key is only available here
    steps:
      - name: Get write token
        id: app
        uses: actions/create-github-app-token@<sha> # use the line the script printed
        with:
          client-id: ${{ vars.ACME_EXAMPLE_TEAM_CI_WRITE_CLIENT_ID }}
          private-key: ${{ secrets.ACME_EXAMPLE_TEAM_CI_WRITE_PRIVATE_KEY }}
          owner: ${{ github.repository_owner }}
          repositories: ${{ vars.ACME_EXAMPLE_TEAM_CI_WRITE_REPOS }}
          permission-contents: write
          permission-pull-requests: write
      - name: Open the pull request
        env:
          GH_TOKEN: ${{ steps.app.outputs.token }}
        run: gh pr create --repo acme/repo_example_1 --head example-branch --title "..." --body "..."
```

The token lasts one hour and is revoked when the job ends. Pull requests and commits show as made by the app, not by a person.

## Rules for write apps

1. **Protect each target repository's default branch** with a ruleset that requires a reviewed pull request. Don't add the app to its bypass list. Contents write can push to any branch that isn't protected.
2. **Avoid auto-merge** unless the target repository's required checks really gate the change.
3. **Never grant** `workflows`, `administration`, `secrets` or `members`. The script refuses them.
4. **One app per job to be done.** Don't widen an existing write app to unrelated repositories; create another one.

## Change it later

- **Add a target repository:** organization **Settings** → **GitHub Apps** → **Configure** next to the app → **Repository access**. Then add it to the `<APP>_REPOS` variable in the CI repository.
- **Add a permission** from the allowed list: on the app's settings page → **Permissions & events** → change → **Save**. GitHub then asks for the new permission to be accepted on the installation; an organization owner approves it. Add the matching `permission-...: write` line to your workflow.
- **Need a permission that isn't on the list?** Open a pull request in this repository that adds it to `WRITE_PERMISSIONS` in [scripts/onboard.py](../scripts/onboard.py) and explains why. Every new kind of write gets a review.
- **Rotate the key:** same steps as for the read app ([security model](security.md#rotate-a-key)), but the key is an environment secret:
  ```bash
  gh secret set <APP>_PRIVATE_KEY --repo acme/ci_repo_example --env <app-name> < key.pem && rm key.pem
  ```

## Remove it

When CI no longer needs to write, or after a test. `<app-name>` is the app's name, for example `acme-example-team-ci-write`, and `<APP>` is its settings prefix, for example `ACME_EXAMPLE_TEAM_CI_WRITE`.

1. **Delete the app:** organization **Settings** → **Developer settings** → **GitHub Apps** → **Edit** next to the app → **Advanced** → **Delete GitHub App**. This also removes its installation, so no new tokens can be created.
2. **Delete the environment** in each CI repository. This also deletes the key stored in it:
   ```bash
   gh api -X DELETE repos/acme/ci_repo_example/environments/<app-name>
   ```
   Or: the CI repository → **Settings** → **Environments** → the environment → **Delete**.
3. **Delete the two variables** in each CI repository:
   ```bash
   gh variable delete <APP>_CLIENT_ID --repo acme/ci_repo_example
   gh variable delete <APP>_REPOS --repo acme/ci_repo_example
   ```
4. **Remove the token step** from your workflows.

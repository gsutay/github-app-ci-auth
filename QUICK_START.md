# Quick start: replace your CI's personal access token with a GitHub App

You'll set up a GitHub App for your team, prove it works in CI, then swap it in for the personal access token (PAT) your workflows use today. Plan on about 30 minutes, plus any wait for an owner's approval.

**You're done when** your CI passes without the PAT, and the PAT is deleted from your repository and revoked.

**Which app do you need?** Use the least access that does the job:

| Your CI uses the PAT to… | Use |
|---|---|
| *Read* other private repositories (clone, fetch dependencies) | This guide: a read-only app |
| *Change* another repository (open pull requests, start workflow runs) | A separate write app: [Write access](docs/write-access.md). Grant only the write permissions you need. |
| Change *its own* repository | No app: the built-in `GITHUB_TOKEN` with a `permissions:` block |

Many teams need only the read app. If you need both, set up the read app first, then the write app.

## How it works

A **GitHub App** is an identity for CI that belongs to the organization, not to a person. Think of it as a service account. It can't do anything on its own: nothing runs, and no runners or servers are involved.

Three pieces make it work:

| Piece | What it is | Where it lives |
|---|---|---|
| **The app** | The identity. It can only *read code*. | Organization settings → GitHub Apps |
| **The installation** | The list of repositories the app may read | Organization settings → GitHub Apps → Configure |
| **The key** | The app's password, stored as a secret so only CI jobs can use it | Your CI repository → Settings → Secrets and variables → Actions |

**Names:** the secret and the two variables are named after your app, so they never collide with another app's settings. For the app `acme-example-team-ci-read` they are:
- `ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY` (secret)
- `ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID` (variable)
- `ACME_EXAMPLE_TEAM_CI_READ_REPOS` (variable)

This guide uses those names. The script prints yours, ready to paste.

On every CI run, the shared action swaps the key for a **one-hour, read-only token** for exactly the repositories you listed. It then sets up git so `git clone`, `go mod download`, `npm ci` and `pip install` just work. The token is revoked when the job ends.

```mermaid
flowchart LR
  A[CI job starts] --> B[Shared action uses the app's key]
  B --> C[GitHub issues a 1-hour, read-only token<br/>for your listed repositories]
  C --> D[git, Go, npm, pip, Docker<br/>fetch private code]
  D --> E[Job ends: token revoked]
```

Compared with a PAT, a leaked token expires within the hour, can only read, can only reach your listed repositories, and doesn't stop working when someone leaves the company.

## Before you start

- [ ] **A role that can create apps:** organization owner, or the **GitHub App manager** role. Ask an organization owner for it. It's granted for setup only; afterwards you're made a manager of your own app, which is enough to rotate its keys.
- [ ] **Admin access to each CI repository**, so the script can store the app's secret there. It must be in the same organization as the repositories it reads.
- [ ] **A list of the private repositories your CI reads with the PAT.** To find where the PAT is used:
  ```bash
  grep -rn 'secrets\.' .github/workflows/ | grep -v GITHUB_TOKEN
  ```
- [ ] **Tools on your laptop** (Linux, macOS or Windows): Python 3.10+, git, a browser, and the [GitHub CLI](https://cli.github.com/), logged in with permission to add workflow files:
  ```bash
  gh auth login               # if you haven't already
  gh auth refresh -s workflow
  ```
- [ ] **This repository cloned** to your laptop:
  ```bash
  gh repo clone gsutay/github-app-ci-auth && cd github-app-ci-auth
  ```

## Step 1. Dry run (1 minute)

Replace the team name and repositories with yours (the names below are examples):

- **`--ci-repo`**: a repository whose *own* workflows read other private repositories, usually with a PAT today. It doesn't have to be a central build repository: if each of your repositories runs its own CI, every one that reads other repositories is a CI repository. Use one `--ci-repo` for each; the script stores the app's settings in all of them.
- **`--repo`**: a private repository those workflows read. Use one `--repo` for each. A repository can be both a CI repository and one that others read.

```bash
python3 scripts/onboard.py --org acme --team example-team \
  --ci-repo ci_repo_example --repo repo_example_1 --repo repo_example_2 --dry-run
```

Several CI repositories in one run:

```bash
python3 scripts/onboard.py --org acme --team example-team \
  --ci-repo ci_repo_example --ci-repo ci_repo_example_2 \
  --repo repo_example_1 --repo repo_example_2 --dry-run
```

A repository whose CI reads only itself doesn't need the app: the built-in `GITHUB_TOKEN` already covers it.

**One app or several?** One app per team is the usual setup. Every key the app has can read *every* repository in its installation, so if your team's CI repositories read very different sets of repositories (for example, separate product areas), create one app per group: run the script once per group with a different `--team`, such as `example-team-api` and `example-team-web`. The full app name, `<org>-<team>-ci-read`, must fit in 34 characters.

This checks everything that could block you later, and **changes nothing**:
- your access
- the repositories
- the organization's and repository's Actions settings
- whether the app name is free

If it stops, the message says what to fix and who can fix it. Fix it and run it again until you see:

```
Dry run: all checks passed. Nothing was created or changed.
```

## Step 2. Create and install the app (5 minutes)

Run the same command **without** `--dry-run`. The script walks you through two browser pages:

1. **Create the app.** A GitHub page opens with every setting already filled in: read-only, private to the organization, no webhook. Check the name and click **Create GitHub App**. Don't change anything else.
2. **Install the app.** The install page opens:
   - Choose **Only select repositories**, never "All repositories".
   - Select the repositories CI needs to read.
   - Click **Install**. If you're not an owner, the button says **Request**, and an owner has to approve.

   Back in the terminal, press **Enter**. Whatever you selected on the install page is what CI can read: if you added extra repositories there, the script includes them and tells you so.

While this happens, the script stores the app's key as a secret in your CI repository, straight from memory. **Nobody ever sees or downloads the key.**

When it finishes, it prints a summary of everything it created and where to find it:

```
  1. GitHub App "acme-example-team-ci-read": an identity for CI, owned by acme.
  2. Installation: the repositories the app may read: repo_example_1, repo_example_2
  3. In acme/ci_repo_example → Settings → Secrets and variables → Actions:
       secret   ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY
       variable ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID
       variable ACME_EXAMPLE_TEAM_CI_READ_REPOS         repo_example_1,repo_example_2
```

## Step 3. See it work (5 minutes)

At the end, the script offers to open a pull request in your CI repository. Answer **Y**. The PR adds one small workflow, `.github/workflows/gh-app-token-check.yml`, which gets a token and reads each repository.

Open the PR and wait for the **GitHub App token check** to turn green. In the run log you'll see:

```
Token scope verified: exactly the requested repositories (...)
PASS: CI can read acme/repo_example_1 with the app (no PAT used)
Token revoked
```

**Green means the app works.** You haven't touched your real CI yet. You can merge the check workflow or close the PR; either is fine.

If you answered **n**, copy [examples/app-token-check.yml](examples/app-token-check.yml) into `.github/workflows/` yourself. Replace `<sha>` with the current release's commit SHA, which you get from `gh api repos/gsutay/github-app-ci-auth/commits/v1.2.0 --jq .sha`, and `<APP>` with your prefix (for example `ACME_EXAMPLE_TEAM_CI_READ`). Then open a PR.

## Step 4. Replace the PAT in your real workflow

Every job that used the PAT needs two changes:

1. **Check out without saved credentials**, then add the token step. The script printed this step with your names and the exact commit SHA. It's also in the check workflow from Step 3.
   ```yaml
       steps:
         - uses: actions/checkout@<sha>       # keep your existing pinned checkout
           with:
             persist-credentials: false       # add this line
         - name: Get read token               # add this step
           id: app
           uses: gsutay/github-app-ci-auth@<sha>   # same line as the check workflow
           with:
             client-id: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID }}
             private-key: ${{ secrets.ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY }}
             repositories: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_REPOS }}
   ```
2. **Remove the PAT** from the steps that follow. Find your pattern below.

The token reaches only the repositories in `ACME_EXAMPLE_TEAM_CI_READ_REPOS`. If a step needs another repository, see [Later: add repositories](#later-add-repositories).

### Git clone or `insteadOf` rewrite

```yaml
# Before
- run: git config --global url."https://${{ secrets.CI_PAT }}@github.com/".insteadOf "https://github.com/"
- run: git clone https://github.com/acme/repo_example_1
# After: delete the git config line; the token step already set up git
- run: git clone https://github.com/acme/repo_example_1
```

### Checking out a second private repository

```yaml
# Before
- uses: actions/checkout@<sha>
  with:
    repository: acme/repo_example_1
    token: ${{ secrets.CI_PAT }}
# After
- uses: actions/checkout@<sha>
  with:
    repository: acme/repo_example_1
    token: ${{ steps.app.outputs.token }}
    persist-credentials: false
```

### Go modules

```yaml
# Before
- run: git config --global url."https://${{ secrets.CI_PAT }}@github.com/".insteadOf "https://github.com/"
- run: go mod download
  env:
    GOPRIVATE: github.com/acme/*
# After
- run: go mod download
  env:
    GOPRIVATE: github.com/acme/*
```

### npm, yarn or pip dependencies from Git

```yaml
# Before: token inside the URL (package.json / requirements.txt), or an insteadOf rewrite
#   "repo_example_1": "git+https://${CI_PAT}@github.com/acme/repo_example_1.git"
# After: plain URL; git supplies the token
#   "repo_example_1": "git+https://github.com/acme/repo_example_1.git"
- run: npm ci                 # or: pip install -r requirements.txt
```

### Git submodules

```yaml
# Before
- uses: actions/checkout@<sha>
  with:
    submodules: recursive
    token: ${{ secrets.CI_PAT }}
# After: check out without submodules, then fetch them with the app token
- uses: actions/checkout@<sha>
  with:
    persist-credentials: false
- name: Get read token
  uses: gsutay/github-app-ci-auth@<sha>
  with:
    client-id: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID }}
    private-key: ${{ secrets.ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY }}
    repositories: ${{ vars.ACME_EXAMPLE_TEAM_CI_READ_REPOS }}
- run: git submodule update --init --recursive
```

Submodule URLs in `.gitmodules` must use `https://github.com/...`, not `git@github.com:...`.

### Docker builds

Never pass a token as a build argument, because it stays in the image history. Pass it as a build secret instead:

```yaml
# Before
- run: docker build --build-arg GITHUB_TOKEN=${{ secrets.CI_PAT }} .
# After
- run: docker buildx build --secret id=github_token,env=GH_APP_TOKEN .
```

```dockerfile
# Before
ARG GITHUB_TOKEN
RUN git config --global url."https://${GITHUB_TOKEN}@github.com/".insteadOf "https://github.com/" && go mod download
# After (needs "# syntax=docker/dockerfile:1" on the first line)
RUN --mount=type=secret,id=github_token,env=GH_APP_TOKEN \
    git config --global credential.https://github.com.helper \
      '!f() { echo username=x-access-token; echo "password=$GH_APP_TOKEN"; }; f' && \
    go mod download && \
    git config --global --unset credential.https://github.com.helper
```


### GitHub CLI or API calls that read other repositories

```yaml
# Before
- run: gh release download v1.2.3 --repo acme/repo_example_1
  env:
    GH_TOKEN: ${{ secrets.CI_PAT }}
# After
- run: gh release download v1.2.3 --repo acme/repo_example_1
  env:
    GH_TOKEN: ${{ steps.app.outputs.token }}
```

### What the app can't replace

The app is **read-only**. Keep the PAT for now, and tell the platform team, if your CI uses it to:
- push commits or tags
- create releases
- publish packages
- read from GitHub Packages registries
- comment on pull requests
- reach repositories in another organization

For writes to the *same* repository, the built-in `GITHUB_TOKEN` with a `permissions:` block is usually enough. To open pull requests in, or start workflow runs in, *another* repository, set up a separate write app: see [Write access](docs/write-access.md).

## Step 5. Finish

Open a PR with your workflow changes. You're done when every box is checked:

- [ ] The token check from Step 3 is green.
- [ ] Your real CI is green **on a pull request and on the default branch**, with the PAT removed from every workflow.
- [ ] No workflow still references the PAT:
  ```bash
  grep -rn 'CI_PAT' .github/   # use your PAT secret's name; expect no output
  ```
- [ ] The PAT secret is deleted from the repository:
  ```bash
  gh secret delete CI_PAT --repo acme/ci_repo_example
  ```
- [ ] The PAT's owner has revoked it: GitHub → their profile → **Settings** → **Developer settings** → **Personal access tokens** → **Delete**.

## Later: add repositories

You set the app up once. Don't run the script again for the same app: it creates a new app every time, and it stops if your app's name is already taken.

### Your CI needs to read another repository

1. **Add it to the installation:** organization **Settings** → **GitHub Apps** → **Configure** next to your app → **Repository access** → select the repository → **Save**. If you aren't an organization owner, an owner may need to approve the change.
2. **Add it to the variable** in each CI repository whose workflows read it. The command sets the whole list, so include the repositories already there:
   ```bash
   gh variable set ACME_EXAMPLE_TEAM_CI_READ_REPOS --repo acme/ci_repo_example \
     --body "repo_example_1,repo_example_2,repo_example_3"
   ```

Do them in that order. If the variable lists a repository the app isn't installed on, the token step fails with `Token scope check failed`. To remove a repository, do the reverse: take it out of the variable first, then out of the installation.

### Another repository's CI needs the app

For a CI repository added after setup:

1. Add any new repositories it reads to the installation (step 1 above).
2. **Give it its own key.** You need to be an organization owner or a manager of this app. Nobody can copy the existing key: GitHub never shows a stored secret again. On the app's settings page (organization **Settings** → **Developer settings** → **GitHub Apps** → **Edit**), under **Private keys**, select **Generate a private key**. Store it and delete the downloaded file:
   ```bash
   gh secret set ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY --repo acme/ci_repo_example_2 < key.pem && rm key.pem
   ```
3. **Set the two variables.** The client ID is the same for every repository; copy it from your first CI repository:
   ```bash
   gh variable set ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID --repo acme/ci_repo_example_2 \
     --body "$(gh variable get ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID --repo acme/ci_repo_example)"
   gh variable set ACME_EXAMPLE_TEAM_CI_READ_REPOS --repo acme/ci_repo_example_2 --body "repo_example_1"
   ```
   List only the repositories *this* repository's CI reads.
4. **Prove it works:** copy `.github/workflows/gh-app-token-check.yml` from your first CI repository into a PR on the new one, and wait for the check to turn green. Then follow [Step 4](#step-4-replace-the-pat-in-your-real-workflow).

A separate key for each CI repository means you can delete one, for example if that repository stops using the app, without breaking the others. A new key doesn't reach any more repositories: what a key can read is set by the installation.

## Troubleshooting

| What you see | What it means and what to do |
|---|---|
| The script stops before creating anything | The message lists each blocker and who can fix it. Nothing was created; fix them and run it again. |
| `Python could not connect to https://api.github.com` or `CERTIFICATE_VERIFY_FAILED` | Python on your laptop doesn't trust GitHub's certificate, although `gh` works. With Python from python.org on a Mac, run `open "/Applications/Python 3.x/Install Certificates.command"` (use your version). Behind a company proxy, set `SSL_CERT_FILE` to your company's certificate bundle. Then run the script again. |
| `Unable to resolve action` or `not allowed to be used` | Your organization's Actions policy blocks the shared action. An organization owner allows `gsutay/github-app-ci-auth@*` (and `actions/create-github-app-token@*`) under Settings → Actions → General, or you mirror this repository into your organization and rerun the script with `--action-repo`. The dry run reports this before anything is created. |
| `Input rejected: client-id is empty or invalid` | The workflow can't see `ACME_EXAMPLE_TEAM_CI_READ_CLIENT_ID`. Check the name is spelled exactly as the script printed, and that the workflow is in the repository where the script stored it. Runs from forks never receive these settings; this is expected. |
| `Token scope check failed` | `ACME_EXAMPLE_TEAM_CI_READ_REPOS` lists a repository the app isn't installed on. Add it on the installation page, or remove it from the variable. |
| `could not read Username` or `Repository not found` on a git fetch | That repository isn't in `ACME_EXAMPLE_TEAM_CI_READ_REPOS`, or `actions/checkout` is missing `persist-credentials: false`. |
| `Resource not accessible by integration` | The step is trying to *write*. The app only reads; see "What the app can't replace". |
| Checks pass on the default branch but fail on a fork's PR | Expected: GitHub doesn't give secrets to fork PRs. |

## Good to know

- **Lifetime:** tokens last one hour. Fetch private dependencies early in the job; don't wait 60 minutes and then run `git fetch`.
- **Key rotation:** keys don't expire. To rotate one, generate a new private key on the app's settings page, then store it and delete the downloaded file:
  ```bash
  gh secret set ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY --repo acme/ci_repo_example < key.pem
  ```
  Finally, delete the old key on the app's settings page.
- **Several organizations:** each organization needs its own app, because an app only reads repositories in its own organization. Run the script once per organization with its `--org`.
- **Internal mirror:** if your enterprise only allows actions from inside the organization, mirror this repository there (keep the release tags) and pass `--action-repo your-org/github-app-ci-auth`. The script then pins the mirror in the workflows it writes.
- **Self-hosted runners** need runner version 2.327.1 or later (the token step runs on Node 24), Python 3, git, and network access to GitHub.
- **Don't rename the app** after setup. The secret and variable names keep the original name, which gets confusing.
- **Scope of a leak:** the key can read every repository in your app's installation. That's why each team gets its own app and only selects what it needs. Details: [security model](docs/security.md).

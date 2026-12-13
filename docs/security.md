# Security model and operations

How the per-team GitHub App keeps CI access narrow, what a leak would expose, and what to do when a key needs rotating or is exposed. For setup, see the [Quick Start](../QUICK_START.md).

## How access is limited

| Control | How it works | Enforced by |
|---|---|---|
| One app per team | Each team has its own app, key, and installation. Teams never share a key. | `scripts/onboard.py` creates a new app per run |
| Read-only | The app can only read code (Contents and Metadata read). It cannot push, release, or change settings. | The app's settings; the action always requests Contents read, and `scripts/check.py` fails if it asks for more |
| Selected repositories only | The installation lists the repositories the app may read. Never "All repositories". | Install page; the script reports what was selected |
| Same organization only | The action only requests repositories in the workflow's own organization. | `scripts/validate_inputs.py` |
| Narrow, short-lived tokens | Each job gets a token for exactly the repositories in `<APP>_REPOS`, valid for one hour, revoked when the job ends. | `actions/create-github-app-token`; `scripts/verify_scope.py` fails the job if the token reaches anything else |
| Key never on disk | The key goes from GitHub straight into the repository secret. Nobody downloads or sees it. | `scripts/onboard.py` |
| No overwrites | Each app's settings are named after it, and the script refuses to start if any name already exists. | `scripts/onboard.py` |
| Token not written to files | Git reads the token from the environment when it needs it; it is not stored in git config or image layers. | `action.yml`; Docker secret mounts |
| Pinned code | Workflows reference the action and its dependencies by full commit SHA. | `scripts/check.py` |
| Protected releases | Every change to `main` needs a pull request with code-owner review and passing checks. Release tags (`v*`) can only be created by admins and can never be moved or deleted, so a released version always means the same code. | Repository rulesets `main` and `release tags` |
| Who can use the action | Any repository whose organization's Actions policy allows `gsutay/github-app-ci-auth` (or your internal mirror of it). Using the action grants nothing by itself: without the app's key it can't mint a token. | Organization Settings → Actions → General (allowed actions) |
| Few app managers | The organization-wide app manager role is granted only while someone sets up an app; afterwards they manage only their own app. | Organization owners; see [Grant and remove the App manager role](#grant-and-remove-the-app-manager-role-organization-owners) |

## Write apps

Some CI must change other repositories, for example to open pull requests. Those teams create a **separate write app** with `--write` ([guide](write-access.md)), never by adding write to their read app.

| Control | How it works | Enforced by |
|---|---|---|
| Named writes only | Only `contents`, `pull-requests` and `actions` can be granted; never workflows, administration, secrets or members. Adding one needs a reviewed change. | `scripts/onboard.py` (`WRITE_PERMISSIONS`) |
| Default branch only | The key is stored in an environment that only the CI repository's default branch can use, so pull-request builds and other branches never get it. | `scripts/onboard.py` |
| Target repositories only | Installed only on the repositories CI writes to. | Install page |
| Reviewed changes in targets | Each target's default branch requires a reviewed pull request, and the app isn't on the bypass list. | The target's rulesets (the team sets these up) |

A leaked write key can write, within its permissions, to every repository in that app's installation until the key is deleted. Treat a suspected leak like a read key, but faster: [suspend first](#suspected-key-exposure).

## What a leak exposes

**A leaked token** reads only the repositories it was issued for, for at most one hour, and is revoked when the job ends.

**A leaked private key** is the bigger risk. Anyone holding it can mint tokens for **every repository in that app's installation**, read-only, until the key is deleted. Asking for fewer repositories in a workflow doesn't limit what a stolen key can do; only the installation does. This is why each team gets its own app and selects only what it needs.

## Supply chain: trusting this action

Your workflows run this repository's code with your app's private key in scope, so treat it like
any third-party action:

- **Pin by full commit SHA**, never by tag or branch. The onboarding script writes SHA pins with the
  version as a comment, and Dependabot (`github-actions` ecosystem) proposes updates as reviewable
  pull requests.
- **Read what you pin.** The action is about 80 lines of YAML plus two short Python scripts
  (`scripts/validate_inputs.py`, `scripts/verify_scope.py`) and GitHub's own
  `actions/create-github-app-token`, itself pinned by SHA.
- **Or mirror it.** Enterprises that only allow internal actions can mirror this repository into
  their organization, review it there, and pass `--action-repo` to the onboarding script.

## Accepted risk

The key is stored as a **repository secret** so that pull-request builds can use it. That means:

- **People who can push branches** to the CI repository could change a workflow to copy the key.
- **Code that runs in CI** (dependency install scripts, build plugins, third-party actions) runs alongside the key and could read it.
- **Fork pull requests never receive it**; GitHub withholds secrets from forks.

This is accepted for now because it is strictly better than the PATs it replaces: those sat in the same secrets, exposed to the same people and code, but could reach everything their owner could, often with write access, and were tied to a person. To keep the exposure small:

- Select only the repositories CI really needs.
- Limit who has write access to the CI repository, and review workflow changes.
- Pin third-party actions by SHA, and keep dependency installs to trusted sources.

**Roadmap:** move keys out of team repositories entirely: a central service would issue tokens to CI jobs after checking their GitHub identity, so no team repository holds a key.

## Operations

### Grant and remove the App manager role (organization owners)

Creating an app in the organization needs an organization owner or the **App manager** organization role. That role isn't limited to the apps a person creates: it lets them manage **every** GitHub App the organization owns, including generating a new private key for another team's app. Anyone holding it could read everything any app's installation can read. So grant it only for setup, and use per-app managers after that.

**For setup:**
1. Add the person to the team that holds the role (organization **Teams** → `app-managers` → **Add a member**). The team gets the role under organization **Settings** → **Organization roles** → **Role assignments**.
2. They follow the [Quick Start](../QUICK_START.md) and create their app.
3. Remove them from the team.

**For upkeep afterwards:** make them a manager of their own app only. Open the app's settings (organization **Settings** → **Developer settings** → **GitHub Apps** → **Edit**), then **App managers**, search for the person or their team, and select **Grant**. An app manager can rotate that app's keys and change its settings. They can't change which repositories its installation covers: adding a repository the person doesn't administer still needs an organization owner.

**Review regularly:** check who holds the role under **Settings** → **Organization roles** → **Role assignments**. Remove any person or team that isn't setting up an app right now, after granting them per-app access to the apps they own.

### Approve an install request (organization owners)

A team member who isn't an admin of every repository they select sees **Request** instead of **Install**, and the request goes to the organization's owners. Owners get an email (depending on their notification settings). The request also waits in organization **Settings** → **Requests from members**.

Before approving:
- The app should be the team's onboarding app, named like `<org>-<team>-ci-read` unless the team chose another name.
- The repositories should be ones that team's CI needs to read. The app can only ever read; it can't request more.
- If the list is wider than the team needs, decline and ask the team to request again with only the repositories it needs. Approving grants access to every repository listed in the request.

The team's CI settings are already stored. Their check pull request passes once the request is approved.


### Rotate a key

Keys don't expire, and GitHub has no API to create them, so rotation is a short manual step. Do it on your organization's schedule, and whenever someone with access to the key leaves the team. You need to be an organization owner or a manager of that app.

1. Open the app's settings (organization **Settings** → **Developer settings** → **GitHub Apps** → **Edit**), and under **Private keys** select **Generate a private key**. A `.pem` file downloads.
2. Store it, then delete the file:
   ```bash
   gh secret set <APP>_PRIVATE_KEY --repo <org>/<ci-repo> < key.pem && rm key.pem
   ```
3. Run your CI and confirm it passes.
4. On the app's settings page, delete the **old** key.

### Suspected key exposure

1. **Suspend the installation right away**: organization **Settings** → **GitHub Apps** → **Configure** next to the app → **Suspend**. This blocks all new tokens.
2. Delete the exposed key on the app's settings page. Tokens already issued expire within an hour.
3. Report it through your security incident process (see [SECURITY.md](../SECURITY.md)). Review the organization audit log for the app's activity, and assume code in the installation's repositories may have been read.
4. Fix how the key was exposed, then rotate (above) and unsuspend.

### Remove a team's setup

1. Delete the app: organization **Settings** → **Developer settings** → **GitHub Apps** → **Edit** → **Advanced** → **Delete GitHub App**. This also removes its installation.
2. Delete the settings from the CI repository:
   ```bash
   gh secret delete <APP>_PRIVATE_KEY --repo <org>/<ci-repo>
   gh variable delete <APP>_CLIENT_ID --repo <org>/<ci-repo>
   gh variable delete <APP>_REPOS --repo <org>/<ci-repo>
   ```
3. Remove the token step from the team's workflows.

## Not covered yet

- **Write access** (pushing, releases, packages, PR comments): keep those on existing credentials, or use `GITHUB_TOKEN` with a `permissions:` block for the same repository.
- **Several organizations**: one app serves one organization. Teams in another organization create their own app with `--org`.
- **Jenkins and on-premises CI** (roadmap). Installation tokens always last one hour, so long builds will need a way to refresh them.

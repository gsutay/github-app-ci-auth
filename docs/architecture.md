# Architecture and design decisions

Why the toolkit is built the way it is. For setup, see the [Quick Start](../QUICK_START.md); for
the threat model, see [security.md](security.md).

## Components

```mermaid
flowchart LR
  subgraph Laptop["Team member's laptop (once per team)"]
    O[scripts/onboard.py]
  end
  subgraph GitHub
    APP[GitHub App<br/>Contents: read]
    INST[Installation<br/>selected repos only]
    SEC[CI repo secret<br/>&lt;APP&gt;_PRIVATE_KEY]
    VARS[CI repo variables<br/>&lt;APP&gt;_CLIENT_ID, &lt;APP&gt;_REPOS]
  end
  subgraph CI["Every CI run"]
    A[action.yml] --> V[validate_inputs.py]
    A --> T[actions/create-github-app-token]
    A --> S[verify_scope.py]
    A --> G[git credential helper]
  end
  O -- manifest flow --> APP
  O -- guided install --> INST
  O -- key via stdin --> SEC
  O --> VARS
  SEC --> A
  VARS --> A
  T -- 1-hour token --> S
```

## Onboarding flow

```mermaid
sequenceDiagram
    autonumber
    actor U as Team member
    participant S as onboard.py
    participant B as Browser
    participant GH as GitHub
    U->>S: --org --team --ci-repo --repo [--dry-run]
    S->>GH: preflight via gh: login, org role, repos, Actions policies, name collisions, TLS
    alt any blocker
        S-->>U: "Nothing was created" + what to fix and who can fix it
    end
    S->>B: open local page that POSTs the app manifest (state token)
    B->>GH: create app (read-only, private, no webhook)
    GH-->>S: redirect to 127.0.0.1 with one-time code
    S->>GH: exchange code → app id, client id, private key (in memory)
    S->>GH: gh secret set (key on stdin), gh variable set
    S->>B: open install page (only select repositories)
    U->>GH: select repos, Install (or Request)
    S->>GH: app JWT (signed in memory) → list installation repos
    S->>GH: sync <APP>_REPOS to what was installed
    S->>GH: optional check PR proving CI can read with the app
    S-->>U: summary of everything that now exists
```

## Decisions

### A GitHub App per team, not one shared app

Any key of an app can mint tokens for every repository in that app's installation. One shared app
would let any CI repository's key read everything. One app per team keeps a leaked key's reach to
that team's selected repositories.

### The manifest flow instead of "create an app" instructions

[App manifests](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest)
let the script pre-fill every setting (read-only, private, no webhook, no OAuth on install), so
nobody can get a permission wrong by hand. GitHub returns the private key directly to the script,
which means the key never has to be downloaded.

### A local callback server bound to 127.0.0.1

The manifest flow needs a redirect URL. The script listens on an ephemeral port on loopback only,
checks a random `state` value with a constant-time comparison, and suppresses request logging so
the one-time code never appears in the terminal.

### Verify the token's scope after minting

`actions/create-github-app-token` narrows a token to the repositories requested, but the action
does not trust that alone. `verify_scope.py` lists what the token can actually reach and fails the
job if the set differs. This catches a wrong `_REPOS` variable, a repository missing from the
installation, and any future change in GitHub's behavior. It fails closed and prints no response
body.

### A git credential helper instead of `insteadOf` URL rewrites

URL rewrites put the token in git config, where it can leak into logs, caches and Docker layers.
The helper reads the token from the environment only when git asks, and is registered for
`https://github.com` only.

### Read key in a repository secret, write key in a default-branch environment

Pull-request builds need the read key, or private dependencies can't be fetched before merge.
Environments with required reviewers would block them. Writes are different: a write key must not
be reachable by anyone who can push a branch, so write apps store their key in an environment that
only the default branch can deploy to.

### Signing the app JWT in pure Python

The script needs an app JWT once, to confirm what was installed. Shelling out to `openssl` would
require handing it the key. On Linux and macOS that worked through an anonymous pipe (`/dev/fd`),
but Windows has no equivalent that `openssl` accepts, and a temporary file would break the "never
on disk" guarantee. RS256 (RSASSA-PKCS1-v1_5 with SHA-256) is short and fully specified, so
`rs256_sign` implements it with the standard library:

- parses PKCS#1 and PKCS#8 PEM keys with a strict, minimal DER reader
- applies RSA blinding so the private-key operation's timing doesn't depend on the message
- verifies every signature with the public exponent before using it
- is cross-checked against `openssl dgst -verify` in CI on all three operating systems

It is used for one short-lived (9-minute) JWT per onboarding run, on the user's own machine.

### Standard library only

The scripts run on engineers' laptops and in CI with no install step, no virtual environment and no
supply-chain surface beyond Python itself and the GitHub CLI.

### Dry run first, and explain every blocker

The most common onboarding failures are permissions and policies the user can't see or fix
themselves. The preflight finds them before anything is created and says who can fix each one, so
a run never leaves a half-created app behind.

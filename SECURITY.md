# Security policy

## Report a vulnerability in this project

Please **don't open a public issue**. Use GitHub's private reporting instead:
**[Report a vulnerability](https://github.com/gsutay/github-app-ci-auth/security/advisories/new)**
(repository **Security** tab → **Report a vulnerability**).

Include what you found, how to reproduce it, and the impact you expect. You'll get an
acknowledgement within a few days. Fixes are released as a new version, with a GitHub security
advisory when users need to act.

In scope: the action (`action.yml` and the scripts it runs), the onboarding script, and the
guidance in this repository's documentation.

## Supported versions

Only the latest release is supported. Pin it by full commit SHA (see [QUICK_START.md](QUICK_START.md)).

## If your own app key or token was exposed

That's an incident in your organization, not a vulnerability in this project:

1. **Contain it now:** suspend the app's installation and delete the exposed key. The steps are in
   [suspected key exposure](docs/security.md#suspected-key-exposure).
2. **Report it** through your organization's security incident process, and tell the team that owns
   the app.

Never put keys, tokens, private source, or unredacted logs in an issue, pull request, or chat.
Deleting a leaked file from a branch doesn't revoke anything: the key has to be deleted, and
history, artifacts, and caches checked.

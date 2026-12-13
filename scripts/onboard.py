#!/usr/bin/env python3
"""Set up a read-only GitHub App so a team's CI can stop using a personal access token.

    python3 scripts/onboard.py --org acme --team example-team \\
        --ci-repo ci_repo_example --repo repo_example_1 --repo repo_example_2

What it does (see QUICK_START.md for the full walkthrough):
  1. Checks your gh login, the repositories, and every Actions setting that could
     block CI later, before creating anything.
  2. Opens a pre-filled "create GitHub App" page (read-only, private, no webhook).
     You click "Create GitHub App".
  3. Stores the app's private key as a CI repository secret, straight from memory
     (never written to disk or shown), plus its client ID and repository list as
     variables. Names come from the app's name, e.g. for acme-example-team-ci-read:
     ACME_EXAMPLE_TEAM_CI_READ_PRIVATE_KEY, _CLIENT_ID and _REPOS. App names are unique,
     so these never overwrite another app's settings.
  4. Opens the install page. You pick the repositories CI needs and click "Install".
     Whatever you pick there is what CI can read; the script syncs the _REPOS variable.
  5. Offers to open a pull request that adds a small check workflow, so you can see
     the app work before changing your real CI.

Write access (separate app, see docs/write-access.md):

    python3 scripts/onboard.py --org acme --team example-team --write contents,pull-requests \\
        --ci-repo ci_repo_example --repo repo_example_1

  --write creates a different app (ORG-TEAM-ci-write) with only the named write permissions,
  installed only on the --repo targets. Its key goes into a GitHub environment that only the CI
  repository's default branch can use, so pull-request builds and other branches never get it.

Enterprises that mirror this repository into their own organization point the script at the
mirror with --action-repo OWNER/REPO.

Requires: Python 3.10+, the GitHub CLI (gh) logged in, and a browser. Works on Linux, macOS
and Windows. Uses only the Python standard library.
"""
import argparse
import base64
import fnmatch
import hashlib
import html
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
API = 'https://api.github.com'
WEB = 'https://github.com'
# The shared action CI pins to. --action-repo changes it, for example to an internal mirror.
DEFAULT_ACTION_REPO = 'gsutay/github-app-ci-auth'
ACTION_REPO = DEFAULT_ACTION_REPO
# The release teams pin to. The script looks up this tag's commit at run time, so the
# workflows it writes pin exactly the tagged commit. Empty means "this checkout's commit".
ACTION_VERSION = 'v1.2.0'
HOMEPAGE = f'{WEB}/{ACTION_REPO}'
QUICK_START = f'{HOMEPAGE}/blob/main/QUICK_START.md'
CHECK_WORKFLOW = ROOT / 'examples' / 'app-token-check.yml'
CHECK_WORKFLOW_PATH = '.github/workflows/gh-app-token-check.yml'
TOKEN_ACTION = 'actions/create-github-app-token'
API_HEADERS = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
               'User-Agent': 'github-app-ci-auth-onboard'}
NAME = re.compile(r'[A-Za-z0-9_.-]{1,100}')
ORG = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})')
TEAM = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,30})')
APP_NAME_MAX = 34
READ_PERMISSIONS = {'contents': 'read', 'metadata': 'read'}
# Write permissions --write may grant, as flag name -> GitHub permission name. Adding one needs a
# reviewed change here. Never add workflows, administration, secrets or members: a CI key with
# those could change other repositories' CI or settings.
WRITE_PERMISSIONS = {'contents': 'contents', 'pull-requests': 'pull_requests', 'actions': 'actions'}
TOKEN_ACTION_PIN = re.compile(r'actions/create-github-app-token@([0-9a-f]{40}) # (v\S+)')
BROWSER_TIMEOUT = 15 * 60
SKIP_ANSWERS = ('skip', 's', 'n', 'no')


class OnboardError(Exception):
    """A problem the user can fix; the message says how."""


def say(message=''):
    print(message, flush=True)


# ---------------------------------------------------------------- validation

def set_action_repo(repo):
    """Point the script at the shared action's repository (default: the public original)."""
    global ACTION_REPO, HOMEPAGE, QUICK_START
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}', repo or ''):
        raise OnboardError(f'--action-repo must look like OWNER/REPO, not {repo!r}')
    ACTION_REPO = repo
    HOMEPAGE = f'{WEB}/{ACTION_REPO}'
    QUICK_START = f'{HOMEPAGE}/blob/main/QUICK_START.md'


def repo_name(value, org):
    if '/' in value:
        owner, _, value = value.partition('/')
        if owner.lower() != org.lower():
            raise OnboardError(f'{owner}/{value}: repositories must be in {org}')
    if not NAME.fullmatch(value) or value in ('.', '..'):
        raise OnboardError(f'{value!r} is not a valid repository name')
    return value


def default_app_name(org, team, write=False):
    return f'{org}-{team}-ci-{"write" if write else "read"}'[:APP_NAME_MAX].rstrip('-')


def parse_write(value):
    """Turn '--write contents,pull-requests' into sorted GitHub permission names."""
    names = [n.strip().lower() for n in re.split(r'[\s,]+', value or '') if n.strip()]
    unknown = sorted(set(names) - set(WRITE_PERMISSIONS))
    if not names or unknown:
        raise OnboardError(f'--write takes one or more of: {", ".join(WRITE_PERMISSIONS)}'
                           + (f' (not allowed: {", ".join(unknown)})' if unknown else '')
                           + '. To allow another, open a pull request in ' + ACTION_REPO + '.')
    return sorted({WRITE_PERMISSIONS[n] for n in names})


def app_permissions(write):
    """The app's permissions: read-only by default, or metadata read plus the named writes."""
    if not write:
        return dict(READ_PERMISSIONS)
    return {'metadata': 'read', **{name: 'write' for name in write}}


def token_action_ref():
    """actions/create-github-app-token pinned exactly as action.yml pins it."""
    match = TOKEN_ACTION_PIN.search((ROOT / 'action.yml').read_text(encoding='utf-8'))
    if not match:
        raise OnboardError('action.yml does not pin actions/create-github-app-token by SHA')
    return f'{TOKEN_ACTION}@{match[1]} # {match[2]}'


def app_slug(name):
    """GitHub's URL name for an app, e.g. 'Acme Example Team' -> 'acme-example-team'."""
    return re.sub(r'[^a-z0-9_-]+', '-', name.lower()).strip('-')


def settings_names(slug):
    """Secret and variable names for one app. App names are unique on GitHub, so these are too.

    GitHub allows only letters, digits and underscores, not starting with a digit or GITHUB_.
    """
    prefix = re.sub(r'[^A-Za-z0-9]+', '_', slug).strip('_').upper()
    if not prefix or prefix[0].isdigit() or prefix.startswith('GITHUB_'):
        prefix = 'APP_' + prefix
    return {'prefix': prefix, 'key': f'{prefix}_PRIVATE_KEY',
            'client_id': f'{prefix}_CLIENT_ID', 'repos': f'{prefix}_REPOS'}


def find_collisions(names, found):
    """found maps a location description to the setting names there. Matching ignores case."""
    wanted = {n.upper() for n in names}
    return [f'{n} already exists as {where}'
            for where, have in found.items() for n in sorted(wanted & {h.upper() for h in have})]


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description='Set up a GitHub App (read-only unless --write) so CI can stop using a personal access token.')
    parser.add_argument('--org', required=True, help='GitHub organization, e.g. acme')
    parser.add_argument('--team', required=True, help='Short team name used in the app name, e.g. example-team')
    parser.add_argument('--ci-repo', required=True, action='append', dest='ci_repos',
                        help='Repository whose own workflows read other private repositories '
                             '(repeatable: one per CI repository)')
    parser.add_argument('--repo', required=True, action='append', dest='repos',
                        help='Private repository those workflows read (repeatable). '
                             'You can add more on the install page.')
    parser.add_argument('--write', metavar='PERMISSIONS',
                        help='Create a separate WRITE app instead, e.g. --write contents,pull-requests. '
                             f'Allowed: {", ".join(WRITE_PERMISSIONS)}. --repo then lists the repositories '
                             'CI writes to. See docs/write-access.md')
    parser.add_argument('--app-name', help=f'App name (default: ORG-TEAM-ci-read, or ORG-TEAM-ci-write '
                                           f'with --write; max {APP_NAME_MAX})')
    parser.add_argument('--action-repo', default=DEFAULT_ACTION_REPO, metavar='OWNER/REPO',
                        help=f'Repository of the shared action CI will use (default: {DEFAULT_ACTION_REPO}). '
                             'Set this if your enterprise mirrors it internally.')
    parser.add_argument('--dry-run', action='store_true', help='Run every check and show the plan; change nothing')
    args = parser.parse_args(argv)
    try:
        set_action_repo(args.action_repo)
    except OnboardError as exc:
        parser.error(str(exc))
    if not ORG.fullmatch(args.org):
        parser.error('--org is not a valid organization name')
    if not TEAM.fullmatch(args.team):
        parser.error('--team must be lowercase letters, digits and hyphens')
    try:
        args.write = parse_write(args.write) if args.write is not None else []
        args.ci_repos = sorted({repo_name(r, args.org) for r in args.ci_repos}, key=str.lower)
        args.repos = sorted({repo_name(r, args.org) for r in args.repos}, key=str.lower)
    except OnboardError as exc:
        parser.error(str(exc))
    args.permissions = app_permissions(args.write)
    args.app_name = args.app_name or default_app_name(args.org, args.team, bool(args.write))
    if len(args.app_name) > APP_NAME_MAX:
        parser.error(f'--app-name must be at most {APP_NAME_MAX} characters')
    return args


# ---------------------------------------------------------------- gh CLI

def gh(*args, input_text=None, check=True):
    """Run gh. Secrets are passed on stdin only, never as arguments."""
    result = subprocess.run(['gh', *args], input=input_text, capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=120)
    if check and result.returncode != 0:
        raise OnboardError(f'gh {" ".join(args[:2])} failed: {result.stderr.strip() or "no details"}')
    return result


def gh_json(path, check=True):
    result = gh('api', path, check=check)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout or 'null')


def token_scopes():
    result = gh('api', '-i', 'user', check=False)
    for line in result.stdout.splitlines():
        if line.lower().startswith('x-oauth-scopes:'):
            return {s.strip() for s in line.split(':', 1)[1].split(',') if s.strip()}
    return set()


# ---------------------------------------------------------------- Actions settings checks

def allowed_by_patterns(action, patterns):
    """True if an 'Allow specified actions' pattern list (e.g. 'octo-org/*', 'a/b@*') allows action."""
    return any(fnmatch.fnmatchcase(action.lower(), p.split('@')[0].strip().lower()) for p in patterns)


def policy_problem(where, policy, selected, shared_action=None):
    """Explain why an Actions policy would block this setup, or return None.

    shared_action is this repository's action when CI must run it from another owner; it has to
    be allowed as well as GitHub's own token action, which it uses inside.
    """
    if policy is None:
        return None
    if policy.get('enabled') is False:
        return (f'GitHub Actions is turned off in {where}. CI cannot run at all.\n'
                f'      Fix: {where} → Settings → Actions → General → "Allow all actions" (or ask its admin).')
    allowed = policy.get('allowed_actions')
    if allowed == 'local_only':
        return (f'{where} only allows actions from inside the organization, but the token step uses\n'
                f'      GitHub\'s own {TOKEN_ACTION}'
                + (f' and the shared action {shared_action}' if shared_action else '') + '.\n'
                '      Ask an organization owner to allow "actions created by GitHub"'
                + (' and the shared action' if shared_action else '') + ' in Settings → Actions → General'
                + (',\n      or mirror the shared action into your organization and pass --action-repo.'
                   if shared_action else '.'))
    if allowed == 'selected' and selected is not None:
        patterns = selected.get('patterns_allowed') or []
        missing = []
        if not selected.get('github_owned_allowed') and not allowed_by_patterns(TOKEN_ACTION, patterns):
            missing.append(TOKEN_ACTION)
        if shared_action and not allowed_by_patterns(shared_action, patterns):
            missing.append(shared_action)
        if missing:
            return (f'{where} only allows selected actions, and {" and ".join(missing)} '
                    f'{"is" if len(missing) == 1 else "are"} not among them.\n'
                    f'      Ask an organization owner to add '
                    + ', '.join(f'"{m}@*"' for m in missing)
                    + ' in Settings → Actions → General.')
    return None


def access_problem(level, org):
    """Explain why CI in `org` can't use a private or internal shared action, given its Access setting.

    Only applies when the shared action's repository is not public (for example an internal mirror).
    """
    action_org = ACTION_REPO.split('/')[0]
    same_org = org.lower() == action_org.lower()
    if level is None or level == 'enterprise' or (level == 'organization' and same_org):
        return None  # None: only the action's maintainers can see the setting, so don't block
    where = ('repositories in the organization' if same_org
             else f'repositories in the enterprise ({org} and {action_org} must be in the same enterprise)')
    return (f'CI in {org} is not yet allowed to use the shared action in {ACTION_REPO}.\n'
            f'      Without this, CI fails with "Unable to resolve action" or "repository not found".\n'
            f'      Ask a maintainer of {ACTION_REPO} to set: Settings → Actions → General → Access →\n'
            f'      "Accessible from {where}".')


def setting_names_at(path, key):
    result = gh('api', '--paginate', path, '--jq', f'.{key}[].name', check=False)
    return set(result.stdout.split()) if result.returncode == 0 else set()


def existing_settings(org, repo):
    """Every secret and variable name a workflow in this repository could see, by location."""
    target = f'{org}/{repo}'
    found = {
        f'a repository secret in {target}': setting_names_at(f'repos/{target}/actions/secrets', 'secrets'),
        f'a repository variable in {target}': setting_names_at(f'repos/{target}/actions/variables', 'variables'),
        f'an organization secret shared with {target}':
            setting_names_at(f'repos/{target}/actions/organization-secrets', 'secrets'),
        f'an organization variable shared with {target}':
            setting_names_at(f'repos/{target}/actions/organization-variables', 'variables'),
    }
    envs = gh('api', '--paginate', f'repos/{target}/environments', '--jq', '.environments[].name', check=False)
    for env in (envs.stdout.splitlines() if envs.returncode == 0 else []):
        quoted = urllib.parse.quote(env, safe='')
        found[f'a secret in the "{env}" environment of {target}'] = setting_names_at(
            f'repos/{target}/environments/{quoted}/secrets', 'secrets')
        found[f'a variable in the "{env}" environment of {target}'] = setting_names_at(
            f'repos/{target}/environments/{quoted}/variables', 'variables')
    return found


def collision_problems(org, ci_repos, names, environment=None):
    problems = []
    wanted = [names['key'], names['client_id'], names['repos']]
    for name in ci_repos:
        if environment and gh_json(f'repos/{org}/{name}/environments/'
                                   f'{urllib.parse.quote(environment, safe="")}', check=False):
            problems.append(f'{org}/{name} already has an environment named {environment}; '
                            f'the script never changes an existing one')
        for clash in find_collisions(wanted, existing_settings(org, name)):
            problems.append(f'{clash}. The script never overwrites existing settings.\n'
                            f'      If it belongs to an earlier run for this app, you are already set up.\n'
                            f'      Otherwise delete it, or choose another app name with --team or --app-name.')
    return problems


def check_ci_blockers(org, ci_repos, repo_info, uses_shared_action=True):
    problems = []
    action_info = gh_json(f'repos/{ACTION_REPO}', check=False) if uses_shared_action else None
    if uses_shared_action and action_info is None:
        problems.append(f'Cannot find the shared action {ACTION_REPO}, or you cannot see it.\n'
                        f'      Check --action-repo (default {DEFAULT_ACTION_REPO}).')
    action_public = (action_info or {}).get('visibility') == 'public'
    other_owner = ACTION_REPO.split('/')[0].lower() != org.lower()
    shared_action = ACTION_REPO if uses_shared_action and other_owner else None
    org_policy = gh_json(f'orgs/{org}/actions/permissions', check=False)  # owners only
    org_selected = (gh_json(f'orgs/{org}/actions/permissions/selected-actions', check=False)
                    if org_policy and org_policy.get('allowed_actions') == 'selected' else None)
    problem = policy_problem(f'the {org} organization', org_policy, org_selected, shared_action)
    if problem:
        problems.append(problem)
    for name in ci_repos:
        info = repo_info.get(name) or {}
        if uses_shared_action and action_info and not action_public and info.get('visibility') == 'public':
            problems.append(f'{org}/{name} is public. Public repositories cannot use actions from the\n'
                            f'      {action_info.get("visibility", "private")} repository {ACTION_REPO}. '
                            f'Use a private or internal CI repository,\n'
                            f'      or the public action (--action-repo {DEFAULT_ACTION_REPO}).')
        policy = gh_json(f'repos/{org}/{name}/actions/permissions', check=False)
        selected = (gh_json(f'repos/{org}/{name}/actions/permissions/selected-actions', check=False)
                    if policy and policy.get('allowed_actions') == 'selected' else None)
        problem = policy_problem(f'{org}/{name}', policy, selected, shared_action)
        if problem:
            problems.append(problem)
    if (uses_shared_action and action_info and not action_public
            and any(f'{org}/{n}'.lower() != ACTION_REPO.lower() for n in ci_repos)):
        access = gh_json(f'repos/{ACTION_REPO}/actions/permissions/access', check=False)
        problem = access_problem(access.get('access_level') if access else None, org)
        if problem:
            problems.append(problem)
    return problems


# ---------------------------------------------------------------- preflight

def signed_in_login(env=None):
    """Return the github.com login gh uses, or explain why gh can't be used.

    Asks github.com directly instead of running `gh auth status`, which fails when any
    other saved account or host has a problem, even if the github.com login works.
    """
    env = os.environ if env is None else env
    host = env.get('GH_HOST', '').strip().lower()
    if host and host != 'github.com':
        raise OnboardError(f'GH_HOST is set to {host}, but this script works with github.com.\n'
                           '  Run: unset GH_HOST   then run this script again.')
    result = gh('api', 'user', '--hostname', 'github.com', check=False)
    if result.returncode == 0:
        try:
            return json.loads(result.stdout)['login']
        except (ValueError, KeyError, TypeError):
            pass
    detail = result.stderr.strip() or 'no details'
    lines = [f'gh could not sign in to github.com (gh said: {detail}).']
    token_vars = [v for v in ('GH_TOKEN', 'GITHUB_TOKEN') if env.get(v)]
    if token_vars:
        names = ' and '.join(token_vars)
        lines.append(f'  {names} is set in your shell and overrides your gh login. '
                     f'Run: unset {" ".join(token_vars)}   then run this script again.')
    else:
        lines.append('  Run: gh auth login --hostname github.com   then run this script again.')
    lines.append('  To see what gh has saved: gh auth status')
    raise OnboardError('\n'.join(lines))


def preflight(args):
    if not shutil.which('gh'):
        raise OnboardError('gh (the GitHub CLI) is not installed or not on PATH: https://cli.github.com')
    login = signed_in_login()
    check_python_https()
    org = gh_json(f'orgs/{args.org}', check=False)
    if not org:
        raise OnboardError(f'Organization {args.org} not found, or you are not a member')
    membership = gh_json(f'orgs/{args.org}/memberships/{login}', check=False) or {}
    role = membership.get('role')
    say(f'Signed in as {login} ({"owner" if role == "admin" else role or "unknown role"} in {args.org})')

    problems, repo_info = [], {}
    for name in args.repos:
        info = gh_json(f'repos/{args.org}/{name}', check=False)
        if info is None:
            problems.append(f'{args.org}/{name}: not found, or you cannot see it')
        elif info.get('visibility') == 'public' and not args.write:
            problems.append(f'{args.org}/{name}: public; CI can already read it without a token, so leave it out')
    for name in args.ci_repos:
        info = gh_json(f'repos/{args.org}/{name}', check=False)
        repo_info[name] = info
        if info is None:
            problems.append(f'{args.org}/{name}: not found, or you cannot see it')
            continue
        if not info.get('permissions', {}).get('admin'):
            problems.append(f'{args.org}/{name}: you need admin access there to store the app\'s secret')
    slug = app_slug(args.app_name)
    args.names = settings_names(slug)
    args.environment = slug if args.write else None
    if gh_json(f'apps/{slug}', check=False):
        problems.append(f'An app named {args.app_name} already exists. If it is yours, you are already set up;\n'
                        f'      otherwise pick another name with --app-name or --team.')
    if not problems:
        problems += collision_problems(args.org, args.ci_repos, args.names, args.environment)
        problems += check_ci_blockers(args.org, args.ci_repos, repo_info, uses_shared_action=not args.write)
    args.default_branches = {n: (i or {}).get('default_branch') for n, i in repo_info.items()}
    if problems:
        raise OnboardError('Nothing was created. Fix these first, then run the script again:\n  - '
                           + '\n  - '.join(problems))

    args.can_open_pr = 'workflow' in token_scopes() and not args.write
    args.action_sha = None if args.write else resolve_action_sha()
    if not args.action_sha and not args.write:
        say(f'Note: could not find release {ACTION_VERSION or "commit"} of {ACTION_REPO} on GitHub,\n'
            f'      so the script will not open a check pull request. Run "git pull" in this repository\n'
            f'      and try again, or follow QUICK_START.md step 3 by hand.')
    say('Checked: repositories, your access, and the Actions settings CI will need.')
    if role != 'admin':
        say('Note: you are not an organization owner. You need the GitHub App manager role to create\n'
            '      the app. On the install page you may see "Request" instead of "Install"; an owner then\n'
            '      has to approve before CI can use the app.')
    if not args.can_open_pr and not args.write:
        say('Note: the script can open a pull request with a check workflow for you, but your gh login\n'
            '      lacks the "workflow" permission. To enable it: gh auth refresh -s workflow')
    return org['id']


def resolve_action_sha():
    """Full commit SHA of ACTION_VERSION (or of this checkout), confirmed to exist on GitHub."""
    if ACTION_VERSION:
        commit = gh_json(f'repos/{ACTION_REPO}/commits/{ACTION_VERSION}', check=False)
        sha = (commit or {}).get('sha', '')
    else:
        result = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True)
        sha = result.stdout.strip() if result.returncode == 0 else ''
        if gh_json(f'repos/{ACTION_REPO}/commits/{sha}', check=False) is None:
            return None
    return sha if re.fullmatch(r'[0-9a-f]{40}', sha) else None


def action_ref(sha):
    """The uses: reference teams pin: full SHA, with the version as a readable comment."""
    return f'{ACTION_REPO}@{sha}' + (f' # {ACTION_VERSION}' if ACTION_VERSION else '')


# ---------------------------------------------------------------- app creation

def build_manifest(app_name, redirect_url, permissions=None):
    permissions = dict(permissions or READ_PERMISSIONS)
    writes = sorted(k for k, v in permissions.items() if v == 'write')
    description = ('Read-only CI access to selected repositories. Replaces personal access tokens.'
                   if not writes else
                   f'CI write access ({", ".join(writes)}) to selected repositories, '
                   'from default-branch workflows only. Replaces personal access tokens.')
    return {
        'name': app_name,
        'url': HOMEPAGE,
        'description': description,
        'public': False,
        'redirect_url': redirect_url,
        'hook_attributes': {'url': HOMEPAGE, 'active': False},
        'request_oauth_on_install': False,
        'setup_on_update': False,
        'default_permissions': permissions,
        'default_events': [],
    }


def manifest_form(org, manifest, state):
    action = f'{WEB}/organizations/{urllib.parse.quote(org)}/settings/apps/new?state={urllib.parse.quote(state)}'
    value = html.escape(json.dumps(manifest), quote=True)
    return (f'<!doctype html><title>Create GitHub App</title>'
            f'<p>Opening GitHub&hellip;</p>'
            f'<form id="f" method="post" action="{html.escape(action, quote=True)}">'
            f'<input type="hidden" name="manifest" value="{value}">'
            f'<noscript><button type="submit">Continue to GitHub</button></noscript></form>'
            f'<script>document.getElementById("f").submit()</script>').encode()


def create_app(org, app_name, permissions=None, steps=3):
    """Run the manifest flow on 127.0.0.1 and return the one-time code from GitHub."""
    state = secrets.token_urlsafe(32)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the code out of the terminal
            pass

        def reply(self, status, body):
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if url.path == '/':
                self.reply(200, form)
            elif url.path == '/callback':
                query = urllib.parse.parse_qs(url.query)
                if not secrets.compare_digest(query.get('state', [''])[0], state):
                    self.reply(400, b'State mismatch. Close this tab and run the script again.')
                    return
                result['code'] = query.get('code', [''])[0]
                self.reply(200, b'<!doctype html><p>App created. Return to the terminal.</p>')
            else:
                self.reply(404, b'Not found')

    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    redirect = f'http://127.0.0.1:{server.server_port}/callback'
    form = manifest_form(org, build_manifest(app_name, redirect, permissions), state)
    start = f'http://127.0.0.1:{server.server_port}/'
    say(f'\nStep 1 of {steps}: create the app (an identity for CI, owned by {org}, not by you).\n'
        f'  Your browser opens a GitHub page with every setting already filled in.\n'
        f'  Check the name ({app_name}), then click "Create GitHub App". Change nothing else.\n'
        f'  If the browser does not open, visit: {start}')
    webbrowser.open(start)
    server.timeout = 5
    deadline = time.monotonic() + BROWSER_TIMEOUT
    try:
        while 'code' not in result and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not result.get('code'):
        raise OnboardError('Timed out waiting for GitHub. Nothing was stored; run the script again.')
    return result['code']


def api(method, path, token=None, body=None):
    headers = dict(API_HEADERS)
    if token:
        headers['Authorization'] = f'Bearer {token}'
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raise OnboardError(f'GitHub API {method} {path.split("?")[0]} returned {exc.code}') from None
    except (urllib.error.URLError, OSError) as exc:
        raise OnboardError(connection_problem(getattr(exc, 'reason', exc))) from None


def connection_problem(reason):
    """Explain why Python (not gh) can't reach GitHub, and how to fix it."""
    lines = [f'Python could not connect to {API} ({reason}).']
    if 'CERTIFICATE_VERIFY_FAILED' in str(reason):
        version = f'{sys.version_info.major}.{sys.version_info.minor}'
        lines += [
            '  gh works because it uses your computer\'s certificates; this script uses Python\'s own, and',
            '  this Python doesn\'t trust GitHub\'s certificate yet. To fix it:',
            '    - Python from python.org on a Mac: run',
            f'        open "/Applications/Python {version}/Install Certificates.command"',
            '    - Behind a company proxy that inspects HTTPS: point SSL_CERT_FILE at your company\'s',
            '      certificate bundle, for example   export SSL_CERT_FILE=/path/to/company-ca.pem',
            '    - Or use another Python 3.10+, such as Homebrew\'s (brew install python).',
        ]
    else:
        lines.append('  Check your network or proxy settings.')
    lines.append('  Then run this script again.')
    return '\n'.join(lines)


def check_python_https():
    """The dry run only uses gh, so test Python's own HTTPS connection before anything is created."""
    api('GET', '/meta')


def exchange_code(code, org, permissions=None):
    app = api('POST', f'/app-manifests/{urllib.parse.quote(code)}/conversions')
    if app.get('owner', {}).get('login', '').lower() != org.lower():
        raise OnboardError(f'The app was created under {app.get("owner", {}).get("login")}, not {org}. '
                           f'Delete it in its settings and run the script again.')
    if app.get('permissions') != (permissions or READ_PERMISSIONS):
        raise OnboardError(f'The app has unexpected permissions {app.get("permissions")}. '
                           f'Delete it at {app.get("html_url")} and run the script again.')
    return app


# ---------------------------------------------------------------- credentials

def set_repositories_variable(org, ci_repos, names, repos):
    for name in ci_repos:
        gh('variable', 'set', names['repos'], '--repo', f'{org}/{name}', '--body', ','.join(repos))


def create_default_branch_environment(target, environment, branch):
    """Create an environment only `branch` can deploy from, so other branches and PRs can't use it."""
    env_path = f'repos/{target}/environments/{urllib.parse.quote(environment, safe="")}'
    policy = {'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True}}
    gh('api', '-X', 'PUT', env_path, '--input', '-', input_text=json.dumps(policy))
    gh('api', '-X', 'POST', f'{env_path}/deployment-branch-policies', '-f', f'name={branch}', '-f', 'type=branch')


def store_credentials(org, ci_repos, names, app, repos, environment=None, default_branches=None):
    for name in ci_repos:
        target = f'{org}/{name}'
        if environment:
            branch = (default_branches or {}).get(name)
            if not branch:
                raise OnboardError(f'Could not find the default branch of {target}')
            create_default_branch_environment(target, environment, branch)
            gh('secret', 'set', names['key'], '--repo', target, '--env', environment, input_text=app['pem'])
        else:
            gh('secret', 'set', names['key'], '--repo', target, input_text=app['pem'])
        gh('variable', 'set', names['client_id'], '--repo', target, '--body', app['client_id'])
    set_repositories_variable(org, ci_repos, names, repos)
    where = f' (environment {environment}, default branch only)' if environment else ''
    say(f'  Stored the app\'s key{where} and ID in: {", ".join(f"{org}/{n}" for n in ci_repos)}')


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


# ---------------------------------------------------------------- RS256 signing
#
# The app JWT is signed in memory with the standard library, so the key is never written to
# disk or handed to another process, on Linux, macOS and Windows alike. This is RSASSA-PKCS1-v1_5
# with SHA-256 (RFC 8017, section 8.2), the "RS256" algorithm GitHub requires, with RSA blinding
# so the private-key operation's timing doesn't depend on the message. The signature is checked
# with the public exponent before it is used. tests/ cross-checks it against openssl.

RSA_ENCRYPTION_OID = bytes.fromhex('2a864886f70d010101')            # 1.2.840.113549.1.1.1
SHA256_DIGEST_INFO = bytes.fromhex('3031300d060960864801650304020105000420')


def der_item(data, pos, tag):
    """Read one DER item with the expected tag at pos. Returns (value bytes, next position)."""
    if pos + 2 > len(data) or data[pos] != tag:
        raise ValueError('unexpected DER structure')
    length, pos = data[pos + 1], pos + 2
    if length & 0x80:
        count = length & 0x7f
        if not 1 <= count <= 4:
            raise ValueError('unsupported DER length')
        length, pos = int.from_bytes(data[pos:pos + count], 'big'), pos + count
    if pos + length > len(data):
        raise ValueError('truncated DER')
    return data[pos:pos + length], pos + length


def rsa_key_numbers(pem):
    """Return (n, e, d) from an RSA private key in PKCS#1 or PKCS#8 PEM form."""
    match = re.search(r'-----BEGIN (RSA )?PRIVATE KEY-----(.+?)-----END (?:RSA )?PRIVATE KEY-----', pem, re.S)
    if not match:
        raise OnboardError('The app key is not an RSA private key in PEM format')
    try:
        der = base64.b64decode(''.join(match[2].split()), validate=True)
        body, _ = der_item(der, 0, 0x30)
        if not match[1]:  # PKCS#8: version, AlgorithmIdentifier, OCTET STRING holding the PKCS#1 key
            _, pos = der_item(body, 0, 0x02)
            algorithm, pos = der_item(body, pos, 0x30)
            oid, _ = der_item(algorithm, 0, 0x06)
            if oid != RSA_ENCRYPTION_OID:
                raise ValueError('not an RSA key')
            inner, _ = der_item(body, pos, 0x04)
            body, _ = der_item(inner, 0, 0x30)
        numbers, pos = [], 0
        for _ in range(4):  # version, n, e, d
            value, pos = der_item(body, pos, 0x02)
            numbers.append(int.from_bytes(value, 'big'))
    except ValueError:
        raise OnboardError('The app key could not be read as an RSA private key') from None
    _, n, e, d = numbers
    if n.bit_length() < 2048 or e < 3 or not 1 < d < n:
        raise OnboardError('The app key is not a usable RSA key (GitHub App keys are 2048-bit RSA)')
    return n, e, d


def rs256_sign(pem, message):
    """RSASSA-PKCS1-v1_5 signature of message with SHA-256, using the key in pem."""
    n, e, d = rsa_key_numbers(pem)
    size = (n.bit_length() + 7) // 8
    digest_info = SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    encoded = b'\x00\x01' + b'\xff' * (size - len(digest_info) - 3) + b'\x00' + digest_info
    m = int.from_bytes(encoded, 'big')
    while True:  # blinding factor r with an inverse mod n
        r = secrets.randbelow(n - 3) + 2
        try:
            r_inverse = pow(r, -1, n)
            break
        except ValueError:
            continue
    signature = pow(m * pow(r, e, n) % n, d, n) * r_inverse % n
    if pow(signature, e, n) != m:
        raise OnboardError('Could not sign the app token request (signature self-check failed)')
    return signature.to_bytes(size, 'big')


def app_jwt(client_id, pem, now=None):
    """A 9-minute app JWT, signed in memory. The key never touches disk or another process."""
    now = int(now if now is not None else time.time())
    header = b64url(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())
    payload = b64url(json.dumps({'iat': now - 60, 'exp': now + 540, 'iss': client_id}).encode())
    signing_input = f'{header}.{payload}'.encode()
    return f'{header}.{payload}.{b64url(rs256_sign(pem, signing_input))}'


def installation_status(org, app):
    """Return {'id': ..., 'repos': [names]} for the app's installation in org, or None."""
    jwt = app_jwt(app['client_id'], app['pem'])
    installations = api('GET', '/app/installations?per_page=100', token=jwt)
    match = [i for i in installations if i.get('account', {}).get('login', '').lower() == org.lower()]
    if not match:
        return None
    token = api('POST', f'/app/installations/{match[0]["id"]}/access_tokens', token=jwt,
                body={'permissions': {'metadata': 'read'}})['token']
    try:
        names, page = [], 1
        while True:
            rows = api('GET', f'/installation/repositories?per_page=100&page={page}', token=token)['repositories']
            names += [r['name'] for r in rows]
            if len(rows) < 100 or page >= 50:
                break
            page += 1
    finally:
        try:
            api('DELETE', '/installation/token', token=token)
        except OnboardError:
            pass  # it expires within an hour anyway
    return {'id': match[0]['id'], 'repos': sorted(set(names), key=str.lower),
            'permissions': match[0].get('permissions') or {}}


def reconcile(requested, installed):
    """The install page wins: CI reads exactly what was installed. Returns (final, added, missing)."""
    req = {r.lower() for r in requested}
    inst = {r.lower() for r in installed}
    added = [r for r in installed if r.lower() not in req]
    missing = [r for r in requested if r.lower() not in inst]
    return sorted(installed, key=str.lower), added, missing


def confirm_extra_writes(org, app, status, requested):
    """Write apps: repositories added on the install page are allowed, but only on purpose."""
    while True:
        _, added, _ = reconcile(requested, status['repos'])
        if not added:
            return status
        say(f'\n  You also selected {", ".join(added)} on the install page.\n'
            f'  The app can WRITE to every repository in its installation, so it could change these too.')
        if input('  Keep write access to them? [y/N] ').strip().lower() in ('y', 'yes'):
            return status
        say(f'  Deselect them: {WEB}/organizations/{org}/settings/installations/{status["id"]}\n'
            f'  → Repository access → remove them → Save.')
        input('  Press Enter when done... ')
        status = installation_status(org, app) or status


def install(org, org_id, app, repos, write=False):
    url = f'{WEB}/apps/{app["slug"]}/installations/new/permissions?target_id={org_id}'
    verb = 'write to' if write else 'read'
    say(f'\nStep 2 of {2 if write else 3}: install the app (this decides which repositories CI can {verb}).\n'
        f'  Your browser opens the install page.\n'
        f'    1. Choose "Only select repositories" (never "All repositories").\n'
        f'    2. Select the repositories CI needs to {verb}:\n'
        + ''.join(f'         - {r}\n' for r in repos) +
        ('       Select only these: every repository you add can be written to.\n' if write else
         '       You may add others your CI needs; the script will include them.\n') +
        f'    3. Click "Install" (or "Request" if you are not an owner).\n'
        f'  If the browser does not open, visit: {url}')
    webbrowser.open(url)
    input('\n  Press Enter after you click Install... ')
    while True:
        status = installation_status(org, app)
        if status is not None:
            return status
        say('\n  The app is not installed yet.\n'
            '  If you clicked "Request" (not an owner), an organization owner must approve it first.\n'
            '  You can stop here: your CI settings are stored, and CI will work once it is approved.')
        if input('\n  Press Enter to check again, or type "skip" to finish now: ').strip().lower() in SKIP_ANSWERS:
            return None


# ---------------------------------------------------------------- check pull request

def render_check_workflow(sha, prefix):
    text = CHECK_WORKFLOW.read_text(encoding='utf-8')
    marker = f'{DEFAULT_ACTION_REPO}@<sha>'  # the template names the public action
    if marker not in text or '<APP>' not in text:
        raise OnboardError(f'{CHECK_WORKFLOW} is missing the {marker} or <APP> placeholder')
    body = text.replace(marker, action_ref(sha)).replace('<APP>', prefix).split('\n')
    while body and body[0].startswith('#'):  # drop the template's instructions
        body.pop(0)
    header = ['# Proves this repository\'s CI can read its private dependencies with the team\'s',
              f'# GitHub App instead of a personal access token. Added by {ACTION_REPO} onboarding.',
              '# Safe to delete once your real CI works without the PAT.']
    return '\n'.join(header + body)


def open_check_pr(org, name, sha, prefix):
    target = f'{org}/{name}'
    repo = gh_json(f'repos/{target}')
    default = repo['default_branch']
    base = gh_json(f'repos/{target}/git/ref/heads/{default}', check=False)
    if not base:
        raise OnboardError(f'{target} has no commits on {default} yet; push something first')
    branch = 'gh-app-token-check'
    if gh_json(f'repos/{target}/git/ref/heads/{branch}', check=False):
        branch = f'{branch}-{int(time.time())}'
    gh('api', '-X', 'POST', f'repos/{target}/git/refs', '-f', f'ref=refs/heads/{branch}',
       '-f', f'sha={base["object"]["sha"]}')
    existing = gh_json(f'repos/{target}/contents/{CHECK_WORKFLOW_PATH}?ref={branch}', check=False)
    fields = ['-f', 'message=Add GitHub App token check workflow',
              '-f', 'content=' + base64.b64encode(render_check_workflow(sha, prefix).encode()).decode(),
              '-f', f'branch={branch}']
    if existing:
        fields += ['-f', f'sha={existing["sha"]}']
    gh('api', '-X', 'PUT', f'repos/{target}/contents/{CHECK_WORKFLOW_PATH}', *fields)
    body = ('Adds a small workflow that proves this repository\'s CI can read its private '
            'dependencies with the team\'s GitHub App instead of a personal access token.\n\n'
            'A green check on this pull request means the app works. Merging is optional; '
            f'see [QUICK_START.md]({QUICK_START}) for replacing the PAT in your real CI.')
    pr = gh('pr', 'create', '--repo', target, '--base', default, '--head', branch,
            '--title', 'Add GitHub App token check', '--body', body)
    return pr.stdout.strip().splitlines()[-1]


# ---------------------------------------------------------------- main

def write_summary(args, names, app, status, final_repos):
    ci = ', '.join(f'{args.org}/{n}' for n in args.ci_repos)
    install_line = (f'{WEB}/organizations/{args.org}/settings/installations/{status["id"]}'
                    if status else 'pending (not installed yet)')
    writes = ', '.join(k.replace('_', '-') for k in args.write)
    return '\n'.join([
        '',
        '=' * 78,
        'Done. Here is what now exists (none of it is secret except the key):',
        '',
        f'  1. GitHub App "{app["slug"]}": an identity for CI, owned by {args.org}.',
        f'     It can write ({writes}) to the repositories below, and nothing else.',
        f'     Settings: {app["html_url"]}   (App ID {app["id"]}, client ID {app["client_id"]})',
        '  2. Installation: the repositories the app may write to:',
        f'     {", ".join(final_repos) if status else "(not installed yet)"}',
        f'     Change it: {install_line}',
        f'  3. In {ci}:',
        f'       environment {args.environment}   only the default branch can use it',
        f'       secret   {names["key"]}   in that environment only',
        f'       variable {names["client_id"]}     {app["client_id"]}',
        f'       variable {names["repos"]}         {",".join(final_repos)}',
        '',
        'Next steps:',
        '  1. Protect the default branch of every target repository with a ruleset that requires',
        '     a reviewed pull request, and do not add this app to its bypass list.',
        '  2. Add the token step to a job that runs only on your default branch:',
        write_snippet(names, args.environment, args.write),
        '  3. Remove the PAT once that job works. Guide: docs/write-access.md',
        '=' * 78,
    ])


def write_snippet(names, environment, write):
    p = names['prefix']
    return '\n'.join([
        f'       environment: {environment}          # job level: the key is only here',
        '       steps:',
        '         - name: Get write token',
        '           id: app',
        f'           uses: {token_action_ref()}',
        '           with:',
        f'             client-id: ${{{{ vars.{p}_CLIENT_ID }}}}',
        f'             private-key: ${{{{ secrets.{p}_PRIVATE_KEY }}}}',
        '             owner: ${{ github.repository_owner }}',
        f'             repositories: ${{{{ vars.{p}_REPOS }}}}',
        *[f'             permission-{k.replace("_", "-")}: write' for k in write],
        '         # then use ${{ steps.app.outputs.token }}',
    ])


def summary(args, names, app, status, final_repos, pr_urls):
    ci = ', '.join(f'{args.org}/{n}' for n in args.ci_repos)
    install_line = (f'{WEB}/organizations/{args.org}/settings/installations/{status["id"]}'
                    if status else 'pending (not installed yet)')
    lines = [
        '',
        '=' * 78,
        'Done. Here is what now exists (none of it is secret except the key):',
        '',
        f'  1. GitHub App "{app["slug"]}": an identity for CI, owned by {args.org}.',
        '     It can only read code. It does not run anything by itself.',
        f'     Settings: {app["html_url"]}   (App ID {app["id"]}, client ID {app["client_id"]})',
        '  2. Installation: the repositories the app may read:',
        f'     {", ".join(final_repos) if status else "(not installed yet)"}',
        f'     Change it: {install_line}',
        f'  3. In {ci} → Settings → Secrets and variables → Actions:',
        f'       secret   {names["key"]}   the app\'s key; only CI jobs can use it, nobody can view it',
        f'       variable {names["client_id"]}     {app["client_id"]}',
        f'       variable {names["repos"]}         {",".join(final_repos)}',
        '',
        '  Nothing else was created: no runners (GitHub provides them) and no workflow changes',
        '  except the check pull request below, if you asked for one.',
        '',
        'Next steps:',
    ]
    if pr_urls:
        lines += [f'  1. Open {url} and wait for the "GitHub App token check" to turn green.' for url in pr_urls[:1]]
        lines += [f'     Also: {url}' for url in pr_urls[1:]]
    else:
        lines += ['  1. Add examples/app-token-check.yml to your CI repository and run it (QUICK_START.md, step 3).']
    lines += [
        '  2. Replace the PAT in your real CI workflow (QUICK_START.md, step 4). Add this step:',
        workflow_snippet(names, args.action_sha),
        '  3. When CI is green without the PAT, delete the PAT secret and revoke the PAT: step 5.',
        f'  Guide: {QUICK_START}',
        '=' * 78,
    ]
    return '\n'.join(lines)


def workflow_snippet(names, sha):
    p = names['prefix']
    return '\n'.join([
        '       - name: Get read token',
        '         id: app',
        f'         uses: {action_ref(sha) if sha else ACTION_REPO + "@<sha>"}',
        '         with:',
        f'           client-id: ${{{{ vars.{p}_CLIENT_ID }}}}',
        f'           private-key: ${{{{ secrets.{p}_PRIVATE_KEY }}}}',
        f'           repositories: ${{{{ vars.{p}_REPOS }}}}',
    ])


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles: never crash on '→' and similar
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    args = parse_args(argv)
    try:
        org_id = preflight(args)
        if args.write:
            say(f'\nPlan:\n  App name:       {args.app_name} (in {args.org}, private, WRITE: '
                f'{", ".join(k.replace("_", "-") for k in args.write)})\n'
                f'  CI can write:   {", ".join(args.repos)}\n'
                f'  Key stored in:  {", ".join(args.ci_repos)}, as {args.names["key"]} in the environment\n'
                f'                  {args.environment}, which only the default branch can use\n'
                f'                  (plus variables {args.names["client_id"]} and {args.names["repos"]})')
        else:
            say(f'\nPlan:\n  App name:       {args.app_name} (in {args.org}, private, read-only)\n'
                f'  CI can read:    {", ".join(args.repos)} (you can add more on the install page)\n'
                f'  Key stored in:  {", ".join(args.ci_repos)}, as {args.names["key"]}\n'
                f'                  (plus variables {args.names["client_id"]} and {args.names["repos"]})')
        if args.dry_run:
            say('\nDry run: all checks passed. Nothing was created or changed.')
            return 0
        code = create_app(args.org, args.app_name, args.permissions, 2 if args.write else 3)
        try:
            app = exchange_code(code, args.org, args.permissions)
        except OnboardError as exc:
            raise OnboardError(f'{exc}\n  If organization Settings → Developer settings → GitHub Apps now lists '
                               f'{args.app_name}, delete it (Edit → Advanced → Delete GitHub App) before '
                               f'running again.') from None
        say(f'  Created app {app["slug"]}.')
        names = settings_names(app['slug'])
        try:
            if names != args.names:
                say(f'  GitHub named the app {app["slug"]} (the requested name was taken elsewhere on GitHub).\n'
                    f'  Its settings use that name: {names["prefix"]}_*')
                if args.environment:
                    args.environment = app['slug']
                clashes = collision_problems(args.org, args.ci_repos, names, args.environment)
                if clashes:
                    raise OnboardError('\n  - '.join(['Setting names are already in use:'] + clashes))
            store_credentials(args.org, args.ci_repos, names, app, args.repos,
                              args.environment, args.default_branches)
        except OnboardError as exc:
            raise OnboardError(f'{exc}\n  The app {app["html_url"]} exists but its key was not stored and is '
                               f'now discarded. Delete the app (its settings page, "Advanced" section) '
                               f'and run the script again.') from None

        status = install(args.org, org_id, app, args.repos, bool(args.write))
        if status and args.write:
            status = confirm_extra_writes(args.org, app, status, args.repos)
        app.pop('pem', None)
        app.pop('client_secret', None)
        app.pop('webhook_secret', None)
        final_repos = args.repos
        if status:
            final_repos, added, missing = reconcile(args.repos, status['repos'])
            if added or missing:
                set_repositories_variable(args.org, args.ci_repos, names, final_repos)
            if added:
                say(f'\n  You also selected {", ".join(added)} on the install page.\n'
                    f'  CI can {"WRITE TO" if args.write else "read"} those too, '
                    f'so they were added to {names["repos"]}.\n'
                    f'  If any were selected by mistake, remove them on the installation page.')
            if missing:
                say(f'\n  Not selected on the install page: {", ".join(missing)}. CI cannot use them.\n'
                    f'  To add later: installation page → "Select repositories" → add → Save, then run:\n'
                    f'    gh variable set {names["repos"]} --repo {args.org}/{args.ci_repos[0]} '
                    f'--body "{",".join(final_repos + missing)}"')
            if args.write:
                granted = {k: v for k, v in status['permissions'].items() if k != 'metadata'}
                if granted != {k: 'write' for k in args.write}:
                    say(f'\n  Note: the installation grants {granted}, not the requested writes.')
                say(f'  Verified: CI can write to {", ".join(final_repos)}.')
                say(write_summary(args, names, app, status, final_repos))
                return 0
            say(f'  Verified: CI can read {", ".join(final_repos)}.')

        pr_urls = []
        if status and args.can_open_pr and args.action_sha:
            say(f'\nStep 3 of 3: see it work.\n'
                f'  The script can open a pull request in your CI repository that adds a small check\n'
                f'  workflow ({CHECK_WORKFLOW_PATH}). A green check on that PR proves CI can read the\n'
                f'  repositories with the app, before you touch your real workflows.')
            if input('\n  Open the pull request? [Y/n] ').strip().lower() not in SKIP_ANSWERS:
                for name in args.ci_repos:
                    pr_urls.append(open_check_pr(args.org, name, args.action_sha, names['prefix']))
                    say(f'  Opened {pr_urls[-1]}')
        if args.write:
            say(write_summary(args, names, app, status, final_repos))
            return 0
        say(summary(args, names, app, status, final_repos, pr_urls))
        return 0
    except OnboardError as exc:
        say(f'\nStopped: {exc}')
        return 1
    except KeyboardInterrupt:
        say('\nCancelled.')
        return 130


if __name__ == '__main__':
    sys.exit(main())

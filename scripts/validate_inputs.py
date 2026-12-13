#!/usr/bin/env python3
"""Validate the action's inputs before any token is requested.

Reads INPUT_REPOSITORIES, INPUT_CLIENT_ID and OWNER from the environment. Writes the
normalized, comma-separated repository list to $GITHUB_OUTPUT as `repositories`.
"""
import os
import re
import sys

REPO_NAME = re.compile(r'[A-Za-z0-9_.-]{1,100}')
OWNER_NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})')
CLIENT_ID = re.compile(r'[A-Za-z0-9_.-]{1,100}')
MAX_REPOSITORIES = 100


def parse_repositories(raw, owner):
    """Return a sorted, de-duplicated list of repository names in `owner`.

    Accepts names separated by commas, spaces or newlines. An `owner/` prefix is
    allowed only when it matches the workflow's own organization.
    """
    names = []
    for item in re.split(r'[\s,]+', raw.strip()):
        if not item:
            continue
        if '/' in item:
            prefix, _, item = item.partition('/')
            if prefix.lower() != owner.lower():
                raise ValueError('Repositories must be in the same organization as this workflow')
        if not REPO_NAME.fullmatch(item) or item in ('.', '..'):
            raise ValueError('Repository names must be plain names, without URLs or paths')
        names.append(item)
    unique = sorted(set(names), key=str.lower)
    if not unique:
        raise ValueError('List at least one repository in the repositories input')
    if len(unique) > MAX_REPOSITORIES:
        raise ValueError(f'At most {MAX_REPOSITORIES} repositories are supported')
    return unique


def validate(env):
    owner = env.get('OWNER', '')
    if not OWNER_NAME.fullmatch(owner):
        raise ValueError('Could not determine the workflow organization')
    if not CLIENT_ID.fullmatch(env.get('INPUT_CLIENT_ID', '')):
        raise ValueError('client-id is empty or invalid. Check the <APP>_CLIENT_ID variable name in the '
                         'workflow. Runs from forks never receive these settings.')
    return parse_repositories(env.get('INPUT_REPOSITORIES', ''), owner)


def main():
    try:
        repos = validate(os.environ)
    except ValueError as exc:
        print(f'::error::Input rejected: {exc}', file=sys.stderr)
        return 2
    output = os.environ.get('GITHUB_OUTPUT')
    if output:
        with open(output, 'a', encoding='utf-8') as handle:
            handle.write('repositories=' + ','.join(repos) + '\n')
    print('Inputs valid: ' + ', '.join(repos))
    return 0


if __name__ == '__main__':
    sys.exit(main())

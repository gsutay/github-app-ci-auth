#!/usr/bin/env python3
"""Read-only check of exact installation-token repository scope. Never print token."""
import json
import os
import sys
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def verify(expected, fetch):
    actual = set()
    page = 1
    while True:
        data = fetch(page)
        rows = data['repositories']
        actual.update(row['full_name'].lower() for row in rows)
        if len(rows) < 100:
            break
        page += 1
        if page > 1000:
            raise ValueError('Pagination limit exceeded')
    if actual != {name.lower() for name in expected}:
        raise ValueError('Token repository scope differs from the requested repositories')


def main():
    token = os.environ['GH_TOKEN']
    owner = os.environ['OWNER']
    expected = [f'{owner}/{name}' for name in os.environ['EXPECTED_REPOSITORIES'].split(',') if name]
    api = os.environ.get('GITHUB_API_URL', 'https://api.github.com').rstrip('/')
    if not api.startswith('https://'):
        print('::error::GITHUB_API_URL must use HTTPS', file=sys.stderr)
        return 1
    opener = urllib.request.build_opener(NoRedirect())

    def fetch(page):
        request = urllib.request.Request(
            f'{api}/installation/repositories?per_page=100&page={page}',
            headers={'Authorization': 'Bearer ' + token,
                     'Accept': 'application/vnd.github+json',
                     'X-GitHub-Api-Version': '2022-11-28'})
        with opener.open(request, timeout=30) as response:
            return json.load(response)

    try:
        verify(expected, fetch)
    except Exception:
        print('::error::Token scope check failed: the token can reach repositories other than '
              'the ones listed, or the app is not installed on all of them. Response omitted.',
              file=sys.stderr)
        return 1
    print('Token scope verified: exactly the requested repositories (' + ', '.join(expected) + ')')
    return 0


if __name__ == '__main__':
    sys.exit(main())

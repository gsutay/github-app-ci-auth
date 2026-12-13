#!/usr/bin/env python3
"""Offline release guardrails; no credentials or network access required."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    errors = []
    for path in ROOT.rglob('*'):
        if any(part in ('.git', 'dist', '__pycache__', '.venv') for part in path.relative_to(ROOT).parts):
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if path.suffix in ('.pem', '.key') or path.name == '.env' or path.name.startswith('.env.'):
            errors.append(f'Forbidden credential filename: {path.relative_to(ROOT)}')
        if path.suffix not in ('.md', '.py', '.yml', '.txt'):
            continue
        text = path.read_text(encoding='utf-8')
        if re.search(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----', text):
            errors.append(f'Private-key header: {path.relative_to(ROOT)}')
        if path.suffix == '.md':
            for target in re.findall(r'\]\(([^)]+)\)', text):
                if '://' in target or target.startswith('#'):
                    continue
                if not (path.parent / target.split('#')[0]).exists():
                    errors.append(f'Broken local link in {path.relative_to(ROOT)}: {target}')
        if path.suffix == '.yml':
            for action in re.findall(r'uses:\s*([^\s#]+)', text):
                if action == './':
                    continue  # this repository's own action, tested from the same commit
                if rel.parts[0] == 'examples' and action.endswith('@<sha>'):
                    continue  # placeholder the reader replaces with a pinned SHA
                if not re.fullmatch(r'[\w.-]+/[\w./-]+@[0-9a-f]{40}', action):
                    errors.append(f'Action not SHA-pinned: {action}')
    for workflow in (ROOT / '.github/workflows').glob('*.yml'):
        text = workflow.read_text(encoding='utf-8')
        if 'pull_request_target:' in text or 'secrets: inherit' in text:
            errors.append(f'Unsafe trigger or inherited secrets in {workflow.name}')
    action = (ROOT / 'action.yml').read_text(encoding='utf-8')
    for required in ('using: composite', 'permission-contents: read', 'skip-token-revoke: false',
                     'owner: ${{ github.repository_owner }}', 'scripts/verify_scope.py',
                     'scripts/validate_inputs.py'):
        if required not in action:
            errors.append('Missing action guardrail: ' + required)
    granted = re.findall(r'permission-([a-z-]+):\s*(\S+)', action)
    if granted != [('contents', 'read')]:
        errors.append(f'Action must request only Contents read, found: {granted}')
    result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], cwd=ROOT)
    for error in errors:
        print('FAIL:', error, file=sys.stderr)
    if errors or result.returncode:
        return 1
    print('PASS: offline tests, local documentation links, action pins, and action guardrails')
    return 0


if __name__ == '__main__':
    sys.exit(main())

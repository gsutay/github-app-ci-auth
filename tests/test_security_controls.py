import base64
from contextlib import redirect_stderr
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class ActionInputTests(unittest.TestCase):
    def setUp(self):
        self.validate = module('validate_inputs').validate
        self.env = dict(OWNER='acme', INPUT_CLIENT_ID='Iv23liExample', INPUT_REPOSITORIES='shared-lib')

    def test_accepts_lists_and_normalizes(self):
        env = {**self.env, 'INPUT_REPOSITORIES': 'proto-defs, shared-lib\nacme/shared-lib\n'}
        self.assertEqual(self.validate(env), ['proto-defs', 'shared-lib'])

    def test_rejects_injection_paths_and_other_orgs(self):
        for value in ['', ' , ', '../repo', 'other-org/repo', '$(id)', '..', 'https://github.com/x/y',
                      'a;b', 'repo`id`']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.validate({**self.env, 'INPUT_REPOSITORIES': value})

    def test_rejects_missing_client_id_and_owner(self):
        for key in ('INPUT_CLIENT_ID', 'OWNER'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate({**self.env, key: ''})

    def test_rejects_too_many_repositories(self):
        many = ','.join(f'r{i}' for i in range(101))
        with self.assertRaises(ValueError):
            self.validate({**self.env, 'INPUT_REPOSITORIES': many})


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.verify = module('verify_scope').verify

    def test_rejects_missing_and_extra_repositories(self):
        for names in [[], ['acme/other'], ['acme/shared-lib', 'acme/other']]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.verify(['acme/shared-lib'],
                            lambda _, n=names: {'repositories': [{'full_name': x} for x in n]})

    def test_accepts_exact_scope_case_insensitive(self):
        self.verify(['acme/shared-lib', 'acme/proto-defs'], lambda _: {
            'repositories': [{'full_name': 'Acme/shared-lib'}, {'full_name': 'acme/proto-defs'}]})

    def test_checks_later_pages(self):
        names = [f'acme/repo{i}' for i in range(100)]
        def fetch(page):
            return {'repositories': [{'full_name': n} for n in (names if page == 1 else ['acme/extra'])]}
        with self.assertRaises(ValueError):
            self.verify(names, fetch)


class OnboardTests(unittest.TestCase):
    def setUp(self):
        self.onboard = module('onboard')

    def test_manifest_is_read_only_private_and_quiet(self):
        manifest = self.onboard.build_manifest('acme-payments-ci-read', 'http://127.0.0.1:5000/callback')
        self.assertEqual(manifest['default_permissions'], {'contents': 'read', 'metadata': 'read'})
        self.assertFalse(manifest['public'])
        self.assertFalse(manifest['hook_attributes']['active'])
        self.assertEqual(manifest['default_events'], [])
        self.assertFalse(manifest['request_oauth_on_install'])
        self.assertTrue(manifest['redirect_url'].startswith('http://127.0.0.1:'))

    def test_form_escapes_manifest(self):
        manifest = self.onboard.build_manifest('x"><script>alert(1)</script>', 'http://127.0.0.1:1/callback')
        form = self.onboard.manifest_form('acme', manifest, 'state123').decode()
        self.assertNotIn('<script>alert', form)
        self.assertIn('/organizations/acme/settings/apps/new?state=state123', form)

    def test_args_normalize_and_reject(self):
        args = self.onboard.parse_args(['--org', 'acme', '--team', 'payments', '--ci-repo', 'svc',
                                        '--repo', 'b', '--repo', 'acme/a', '--repo', 'b'])
        self.assertEqual(args.repos, ['a', 'b'])
        self.assertEqual(args.app_name, 'acme-payments-ci-read')
        for bad in (['--repo', 'other/a'], ['--repo', '../a'], ['--team', 'Bad Team']):
            argv = ['--org', 'acme', '--team', 'payments', '--ci-repo', 'svc', '--repo', 'a']
            argv[argv.index(bad[0]) + 1] = bad[1]
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                with open(os.devnull, 'w') as null, redirect_stderr(null):
                    self.onboard.parse_args(argv)

    def test_write_flag_allows_only_listed_permissions(self):
        ob = self.onboard
        self.assertEqual(ob.parse_write('pull-requests, contents'), ['contents', 'pull_requests'])
        self.assertEqual(ob.parse_write('actions'), ['actions'])
        for bad in ('', 'workflows', 'administration', 'contents,secrets', 'members'):
            with self.subTest(bad=bad), self.assertRaises(ob.OnboardError):
                ob.parse_write(bad)
        self.assertFalse({'workflows', 'administration', 'secrets', 'members'} & set(ob.WRITE_PERMISSIONS.values()))
        args = ob.parse_args(['--org', 'acme', '--team', 'release', '--ci-repo', 'tools',
                              '--repo', 'deploy', '--write', 'contents,pull-requests'])
        self.assertEqual(args.app_name, 'acme-release-ci-write')
        self.assertEqual(args.permissions, {'metadata': 'read', 'contents': 'write', 'pull_requests': 'write'})
        read = ob.parse_args(['--org', 'acme', '--team', 'release', '--ci-repo', 'tools', '--repo', 'deploy'])
        self.assertEqual((read.write, read.permissions), ([], {'contents': 'read', 'metadata': 'read'}))
        manifest = ob.build_manifest(args.app_name, 'http://127.0.0.1:1/callback', args.permissions)
        self.assertEqual(manifest['default_permissions'], args.permissions)
        self.assertFalse(manifest['public'])
        self.assertIn('default-branch', manifest['description'])

    def test_write_key_goes_to_default_branch_environment(self):
        ob = self.onboard
        calls = []
        ob.gh = lambda *a, **k: calls.append((a, k)) or subprocess.CompletedProcess([], 0, '', '')
        names = ob.settings_names('acme-release-ci-write')
        app = {'pem': '-----BEGIN KEY-----secret', 'client_id': 'Iv23liExample'}
        ob.store_credentials('acme', ['tools'], names, app, ['deploy'],
                             'acme-release-ci-write', {'tools': 'main'})
        flat = [' '.join(a) for a, _ in calls]
        self.assertIn('-X PUT repos/acme/tools/environments/acme-release-ci-write', flat[0])
        self.assertIn('"custom_branch_policies": true', calls[0][1]['input_text'])
        self.assertIn('name=main', flat[1])
        self.assertIn('--env acme-release-ci-write', flat[2])
        self.assertEqual(calls[2][1]['input_text'], app['pem'])  # key on stdin only
        self.assertFalse(any(app['pem'] in part for part in flat))
        snippet = ob.write_snippet(names, 'acme-release-ci-write', ['contents', 'pull_requests'])
        self.assertIn('environment: acme-release-ci-write', snippet)
        self.assertIn('permission-pull-requests: write', snippet)
        self.assertRegex(snippet, r'actions/create-github-app-token@[0-9a-f]{40} # v')

    def test_write_extras_need_confirmation(self):
        ob = self.onboard
        ob.say = lambda *a: None
        extra = {'id': 1, 'repos': ['ci', 'target'], 'permissions': {}}
        ob.input = lambda prompt='': 'y'
        self.assertEqual(ob.confirm_extra_writes('acme', {}, extra, ['target']), extra)
        answers = iter(['', ''])  # "no", then Enter after deselecting
        ob.input = lambda prompt='': next(answers)
        fixed = {'id': 1, 'repos': ['target'], 'permissions': {}}
        ob.installation_status = lambda org, app: fixed
        self.assertEqual(ob.confirm_extra_writes('acme', {}, extra, ['target']), fixed)

    def test_python_https_problems_are_explained(self):
        message = self.onboard.connection_problem(
            'CERTIFICATE_VERIFY_FAILED certificate verify failed: unable to get local issuer certificate')
        self.assertIn('Install Certificates.command', message)
        self.assertIn('SSL_CERT_FILE', message)
        self.assertIn('network or proxy', self.onboard.connection_problem('timed out'))

    def test_default_app_name_fits_limit(self):
        name = self.onboard.default_app_name('acme', 'a-very-long-team-name-for-testing')
        self.assertLessEqual(len(name), 34)
        self.assertFalse(name.endswith('-'))

    def test_install_page_wins(self):
        final, added, missing = self.onboard.reconcile(['repo_example_1', 'gone'],
                                                       ['repo_example_2', 'Repo_Example_1'])
        self.assertEqual(final, ['Repo_Example_1', 'repo_example_2'])
        self.assertEqual(added, ['repo_example_2'])
        self.assertEqual(missing, ['gone'])

    def test_actions_policies_that_block_ci_are_explained(self):
        problem = self.onboard.policy_problem
        self.assertIsNone(problem('org', {'allowed_actions': 'all'}, None))
        self.assertIsNone(problem('org', None, None))  # not visible to non-owners
        self.assertIn('turned off', problem('repo', {'enabled': False}, None))
        self.assertIn('created by GitHub', problem('org', {'allowed_actions': 'local_only'}, None))
        blocked = {'github_owned_allowed': False, 'patterns_allowed': ['docker/*']}
        self.assertIn('actions/create-github-app-token', problem('org', {'allowed_actions': 'selected'}, blocked))
        for ok in ({'github_owned_allowed': True},
                   {'github_owned_allowed': False, 'patterns_allowed': ['actions/create-github-app-token@*']}):
            with self.subTest(ok=ok):
                self.assertIsNone(problem('org', {'allowed_actions': 'selected'}, ok))

    def test_action_access_problem_for_internal_mirror(self):
        self.onboard.set_action_repo('acme/github-app-ci-auth')  # a private or internal mirror
        problem = self.onboard.access_problem
        self.assertIsNone(problem('organization', 'acme'))
        self.assertIsNone(problem('organization', 'Acme'))
        self.assertIsNone(problem('enterprise', 'other-org'))
        self.assertIsNone(problem(None, 'other-org'))  # unknown: do not block
        self.assertIn('in the organization', problem('none', 'acme'))
        # Another organization needs the enterprise setting.
        self.assertIn('in the enterprise', problem('organization', 'other-org'))
        self.assertIn('Unable to resolve action', problem('organization', 'other-org'))

    def test_check_workflow_is_pinned_and_named(self):
        text = self.onboard.render_check_workflow('a' * 40, 'ACME_PAYMENTS_CI_READ')
        self.assertIn('gsutay/github-app-ci-auth@' + 'a' * 40 + ' # ' + self.onboard.ACTION_VERSION, text)
        self.assertNotIn('<sha>', text)
        self.assertNotIn('<APP>', text)
        self.assertIn('secrets.ACME_PAYMENTS_CI_READ_PRIVATE_KEY', text)
        self.assertIn('vars.ACME_PAYMENTS_CI_READ_CLIENT_ID', text)
        self.assertIn('vars.ACME_PAYMENTS_CI_READ_REPOS', text)

    def test_settings_names_follow_github_rules(self):
        names = self.onboard.settings_names('acme-payments-ci-read')
        self.assertEqual(names['key'], 'ACME_PAYMENTS_CI_READ_PRIVATE_KEY')
        self.assertEqual(names['client_id'], 'ACME_PAYMENTS_CI_READ_CLIENT_ID')
        self.assertEqual(names['repos'], 'ACME_PAYMENTS_CI_READ_REPOS')
        self.assertEqual(self.onboard.settings_names('acme-platform-test-ci-read-2')['prefix'],
                         'ACME_PLATFORM_TEST_CI_READ_2')
        for slug in ('9lives-ci-read', 'github-ci-read'):  # digit start / GITHUB_ prefix not allowed
            with self.subTest(slug=slug):
                self.assertTrue(self.onboard.settings_names(slug)['prefix'].startswith('APP_'))
        for name in self.onboard.settings_names('a-b.c_d')['key'], :
            self.assertRegex(name, r'^[A-Z][A-Z0-9_]*$')

    def test_collisions_found_anywhere_ignoring_case(self):
        names = ['ACME_X_CI_READ_PRIVATE_KEY', 'ACME_X_CI_READ_REPOS']
        found = {'a repository secret in o/r': {'acme_x_ci_read_private_key', 'OTHER'},
                 'a variable in the "prod" environment of o/r': {'ACME_X_CI_READ_REPOS'},
                 'an organization secret shared with o/r': {'GH_APP_PRIVATE_KEY'}}
        clashes = self.onboard.find_collisions(names, found)
        self.assertEqual(len(clashes), 2)
        self.assertTrue(any('environment' in c for c in clashes))
        self.assertEqual(self.onboard.find_collisions(names, {'x': {'UNRELATED'}}), [])

    def test_login_check_uses_github_com_and_explains_failures(self):
        ob = self.onboard
        calls, replies = [], []
        def fake_gh(*args, **kwargs):
            calls.append(args)
            return replies.pop(0)
        ob.gh = fake_gh
        ok = subprocess.CompletedProcess([], 0, stdout='{"login": "octo"}', stderr='')
        replies.append(ok)
        self.assertEqual(ob.signed_in_login({}), 'octo')
        self.assertEqual(calls[-1], ('api', 'user', '--hostname', 'github.com'))
        # A failing login shows gh's own message and points at an overriding token by name only.
        replies.append(subprocess.CompletedProcess([], 1, stdout='', stderr='HTTP 401: Bad credentials'))
        with self.assertRaises(ob.OnboardError) as err:
            ob.signed_in_login({'GH_TOKEN': 'secret-value'})
        self.assertIn('Bad credentials', str(err.exception))
        self.assertIn('unset GH_TOKEN', str(err.exception))
        self.assertNotIn('secret-value', str(err.exception))
        replies.append(subprocess.CompletedProcess([], 1, stdout='', stderr='not logged in'))
        with self.assertRaises(ob.OnboardError) as err:
            ob.signed_in_login({})
        self.assertIn('gh auth login --hostname github.com', str(err.exception))
        # Another host in GH_HOST is reported before gh is called.
        count = len(calls)
        with self.assertRaises(ob.OnboardError) as err:
            ob.signed_in_login({'GH_HOST': 'ghe.example.com'})
        self.assertIn('unset GH_HOST', str(err.exception))
        self.assertEqual(len(calls), count)

    def test_shared_action_must_be_allowed_by_policy(self):
        problem = self.onboard.policy_problem
        shared = 'gsutay/github-app-ci-auth'
        selected = {'allowed_actions': 'selected'}
        only_github = {'github_owned_allowed': True, 'patterns_allowed': []}
        self.assertIn(shared, problem('org', selected, only_github, shared))
        self.assertIsNone(problem('org', selected, only_github))  # same-owner action: not needed
        for patterns in (['gsutay/*'], ['gsutay/github-app-ci-auth@*'], ['GSUTAY/GitHub-App-CI-Auth@v1']):
            with self.subTest(patterns=patterns):
                self.assertIsNone(problem('org', selected, {'github_owned_allowed': True,
                                                            'patterns_allowed': patterns}, shared))
        both = problem('org', selected, {'github_owned_allowed': False, 'patterns_allowed': []}, shared)
        self.assertIn('actions/create-github-app-token', both)
        self.assertIn(shared, both)
        self.assertIn('--action-repo', problem('org', {'allowed_actions': 'local_only'}, None, shared))

    def blockers(self, action_visibility, ci_visibility, access_level='none'):
        ob = self.onboard
        responses = {
            f'repos/{ob.ACTION_REPO}': {'visibility': action_visibility} if action_visibility else None,
            f'repos/{ob.ACTION_REPO}/actions/permissions/access': {'access_level': access_level},
        }
        ob.gh_json = lambda path, check=True: responses.get(path)
        return ob.check_ci_blockers('acme', ['ci'], {'ci': {'visibility': ci_visibility}})

    def test_public_action_works_from_any_repository(self):
        for visibility in ('public', 'private', 'internal'):
            with self.subTest(ci=visibility):
                self.assertEqual(self.blockers('public', visibility), [])

    def test_private_mirror_needs_access_and_non_public_ci(self):
        self.onboard.set_action_repo('other-org/github-app-ci-auth')
        problems = self.blockers('internal', 'public')
        self.assertTrue(any('is public' in p for p in problems))
        self.assertTrue(any('Unable to resolve action' in p for p in problems))
        self.assertEqual(self.blockers('internal', 'private', access_level='enterprise'), [])

    def test_missing_action_repo_is_reported(self):
        self.assertTrue(any('Cannot find the shared action' in p for p in self.blockers(None, 'private')))

    def test_action_repo_flag(self):
        ob = self.onboard
        args = ob.parse_args(['--org', 'acme', '--team', 'payments', '--ci-repo', 'svc', '--repo', 'a',
                              '--action-repo', 'acme/ci-auth-mirror'])
        self.assertEqual(ob.ACTION_REPO, 'acme/ci-auth-mirror')
        self.assertTrue(ob.QUICK_START.startswith('https://github.com/acme/ci-auth-mirror/'))
        text = ob.render_check_workflow('b' * 40, 'ACME_PAYMENTS_CI_READ')
        self.assertIn('acme/ci-auth-mirror@' + 'b' * 40, text)
        with self.assertRaises(SystemExit), open(os.devnull, 'w') as null, redirect_stderr(null):
            ob.parse_args(['--org', 'acme', '--team', 'p', '--ci-repo', 's', '--repo', 'a',
                           '--action-repo', 'not a repo'])
        self.assertEqual(args.action_repo, 'acme/ci-auth-mirror')

    def test_jwt_signing_never_uses_disk_or_subprocesses(self):
        ob = self.onboard
        def forbidden(*args, **kwargs):
            raise AssertionError('the key must stay in this process')
        ob.subprocess.run, ob.subprocess.Popen = forbidden, forbidden
        ob.os.pipe = forbidden
        def pem(kind, body):  # built at run time so secret scanners don't flag this file
            label = kind + 'PRIVATE ' + 'KEY'
            return f'-----BEGIN {label}-----\n{body}\n-----END {label}-----'
        for bad in ('', 'not a key', pem('', 'AAAA'), pem('RSA ', '!!!'), pem('RSA ', 'MAMCAQA=')):
            with self.subTest(bad=bad[:30]), self.assertRaises(ob.OnboardError):
                ob.app_jwt('Iv23liExample', bad)

    @unittest.skipUnless(shutil.which('openssl'), 'openssl not installed')
    def test_jwt_signature_verifies_for_both_key_formats(self):
        ob = self.onboard
        with tempfile.TemporaryDirectory() as tmp:
            pkcs8, pkcs1, pub = (Path(tmp) / n for n in ('k8.pem', 'k1.pem', 'p.pem'))
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048',
                            '-out', str(pkcs8)], check=True, capture_output=True)
            subprocess.run(['openssl', 'pkey', '-in', str(pkcs8), '-pubout', '-out', str(pub)],
                           check=True, capture_output=True)
            # GitHub issues PKCS#1 ("BEGIN RSA PRIVATE KEY"). OpenSSL 3 needs -traditional; LibreSSL doesn't have it.
            for extra in (['-traditional'], []):
                done = subprocess.run(['openssl', 'rsa', '-in', str(pkcs8), *extra, '-out', str(pkcs1)],
                                      capture_output=True)
                if done.returncode == 0 and 'BEGIN RSA PRIVATE KEY' in pkcs1.read_text():
                    break
            keys = [pkcs8.read_text()]
            if 'BEGIN RSA PRIVATE KEY' in pkcs1.read_text():
                keys.append(pkcs1.read_text())
            for pem in keys:
                with self.subTest(format=pem.splitlines()[0]):
                    self.assert_jwt_verifies(ob, pem, pub, Path(tmp))

    def assert_jwt_verifies(self, ob, pem, pub, tmp):
        token = ob.app_jwt('Iv23liExample', pem, now=1_800_000_000)
        header, payload, signature = token.split('.')
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        self.assertEqual(claims, {'iat': 1_799_999_940, 'exp': 1_800_000_540, 'iss': 'Iv23liExample'})
        sig, data = tmp / 's.bin', tmp / 'd.txt'
        data.write_bytes(f'{header}.{payload}'.encode())
        sig.write_bytes(base64.urlsafe_b64decode(signature + '=' * (-len(signature) % 4)))
        result = subprocess.run(['openssl', 'dgst', '-sha256', '-verify', str(pub), '-signature', str(sig),
                                 str(data)], capture_output=True, text=True)
        self.assertIn('Verified OK', result.stdout)


if __name__ == '__main__':
    unittest.main()

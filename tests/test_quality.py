import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from always_on_agent import providers, lifecycle, workspaces, verification, review
from always_on_agent.cli import connect, enqueue, claim, execute, finish


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.db = connect(self.root / 'state/jobs.db')
        self.stop = threading.Event()
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.test')
        self.git('config', 'user.name', 'Test')
        (self.repo / '.gitignore').write_text('hidden\n')
        (self.repo / 'app.py').write_text('VALUE = 1\n')
        (self.repo / 'tests').mkdir()
        (self.repo / 'tests/test_app.py').write_text('assert True\n')
        self.commit()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def git(self, *args):
        return workspaces.git(self.repo, *args)

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'fixture')

    def task(self, **kwargs):
        payload = {'prompt': 'update app', 'check': [sys.executable, '-c', 'import app; assert app.VALUE == 2']}
        payload.update(kwargs)
        ident = enqueue(self.db, 'codex', payload, self.repo, retries=0)
        job = workspaces.prepare(self.db, claim(self.db))
        return ident, job

    def save(self, job, content='VALUE = 2\n'):
        (Path(job['cwd']) / 'app.py').write_text(content)
        finish(self.db, job, None, 'done', hold=True)
        workspaces.capture(self.db, job)

    def test_replay_saved_patch_and_reuse_receipt(self):
        _, job = self.task()
        self.save(job)
        result = verification.verify(self.db, job, self.stop)
        self.assertEqual(result['verdict'], 'accepted', result)
        self.assertEqual((self.repo / 'app.py').read_text(), 'VALUE = 1\n')
        with patch('always_on_agent.verification.subprocess.run', side_effect=AssertionError('must reuse')):
            self.assertEqual(verification.verify(self.db, job, self.stop)['verdict'], 'accepted')

    def test_ignored_workspace_state_cannot_make_patch_pass(self):
        _, job = self.task(check=[sys.executable, '-c', "from pathlib import Path; assert Path('hidden').exists()"])
        self.save(job)
        (Path(job['cwd']) / 'hidden').write_text('only in execution')
        result = verification.verify(self.db, job, self.stop)
        self.assertEqual(result['category'], 'task_result')

    def test_new_nonignored_file_is_replayed(self):
        _, job = self.task(check=[sys.executable, '-c', "from pathlib import Path; assert Path('new.txt').read_text()=='included'"])
        (Path(job['cwd']) / 'new.txt').write_text('included')
        self.save(job)
        self.assertEqual(verification.verify(self.db, job, self.stop)['verdict'], 'accepted')

    def test_tampered_artifact_is_refused(self):
        _, job = self.task()
        self.save(job)
        row = self.db.execute('SELECT path FROM artifact_revisions').fetchone()
        Path(row[0]).write_text('tamper')
        self.assertEqual(verification.verify(self.db, job, self.stop)['category'], 'artifact_failure')
        with self.assertRaisesRegex(ValueError, 'digest'):
            review.bundle(self.db, job['id'], self.root / 'review')

    def test_existing_tests_are_protected(self):
        _, job = self.task()
        (Path(job['cwd']) / 'tests/test_app.py').write_text('assert False\n')
        self.save(job)
        result = verification.verify(self.db, job, self.stop)
        self.assertEqual(result['category'], 'checker_failure')
        self.assertIn('Existing test', result['output'])

    def test_pinned_policy_and_regression_gate(self):
        (self.repo / 'agent-contract.toml').write_text('allowed_paths = ["app.py"]\nregression = [["{python}", "-c", "import app; assert app.VALUE == 3"]]\n')
        self.commit()
        _, job = self.task()
        self.save(job)
        result = verification.verify(self.db, job, self.stop)
        self.assertEqual(result['category'], 'task_result')
        self.assertEqual(result['verdict'], 'rejected')

    def test_unrelated_change_is_refused(self):
        (self.repo / 'agent-contract.toml').write_text('allowed_paths = ["app.py"]\n')
        self.commit()
        _, job = self.task()
        (Path(job['cwd']) / 'unrelated.txt').write_text('x')
        self.save(job)
        self.assertIn('Unrelated', verification.verify(self.db, job, self.stop)['output'])

    def test_contract_cannot_weaken_itself(self):
        (self.repo / 'agent-contract.toml').write_text('max_changed_files = 2\n')
        self.commit()
        _, job = self.task()
        (Path(job['cwd']) / 'agent-contract.toml').write_text('max_changed_files = 999\n')
        self.save(job)
        self.assertIn('cannot be changed', verification.verify(self.db, job, self.stop)['output'])

    def test_contract_validation_at_enqueue(self):
        (self.repo / 'agent-contract.toml').write_text('setup = ["shell command"]\n')
        self.commit()
        with self.assertRaisesRegex(ValueError, 'argv'):
            self.task()

    def test_lockfile_changes_cache_identity(self):
        (self.repo / 'lock.txt').write_text('one')
        (self.repo / 'agent-contract.toml').write_text('lockfiles = ["lock.txt"]\n')
        self.commit()
        _, job = self.task()
        first = json.loads(job['payload'])['_contract_digest']
        (self.repo / 'lock.txt').write_text('two')
        self.commit()
        ident = enqueue(self.db, 'codex', {'prompt': 'second'}, self.repo)
        second = json.loads(self.db.execute('SELECT payload FROM jobs WHERE id=?', (ident,)).fetchone()[0])['_contract_digest']
        self.assertNotEqual(first, second)

    def test_bundle_contains_patch_and_evidence_without_overwrite(self):
        _, job = self.task()
        self.save(job)
        verification.verify(self.db, job, self.stop)
        target = self.root / 'bundle'
        review.bundle(self.db, job['id'], target)
        result = json.loads((target / 'result.json').read_text())
        self.assertEqual(hashlib.sha256((target / 'changes.patch').read_bytes()).hexdigest(), result['artifact']['digest'])
        self.assertIn('accepted', (target / 'REVIEW.md').read_text())
        with self.assertRaises(FileExistsError):
            review.bundle(self.db, job['id'], target)

    def test_process_does_not_accept_hidden_state_and_writes_review_bundle(self):
        # Exercise full execution -> primary acceptance -> failed fresh replay.
        ident = enqueue(self.db, 'codex', {'prompt': 'x', 'check': [sys.executable, '-c', "from pathlib import Path; assert Path('hidden').exists()"]}, self.repo, retries=0)
        def fake(job, stop, db=None, heartbeat=None):
            if job['kind'] == 'codex':
                (Path(job['cwd']) / 'hidden').write_text('x')
                return 'done'
            return execute(job, stop, db, heartbeat)
        with patch('always_on_agent.cli.execute', side_effect=fake):
            lifecycle.process(self.db, claim(self.db), self.stop)
        row = self.db.execute('SELECT status FROM jobs WHERE id=?', (ident,)).fetchone()
        self.assertEqual(row[0], 'failed')
        self.assertTrue(list((self.root / 'state/reviews').glob('*/REVIEW.md')))
        verdict = self.db.execute('SELECT verdict FROM evaluations ORDER BY id DESC LIMIT 1').fetchone()[0]
        self.assertEqual(verdict, 'rejected')

    def test_provider_block_skips_coding_without_blocking_command(self):
        enqueue(self.db, 'codex', {'prompt': 'x', 'isolate': False}, self.repo)
        providers.record(self.db, {}, 'quota', 'limit')
        command = enqueue(self.db, 'command', {'argv': [sys.executable, '-c', 'pass']}, self.repo)
        self.assertEqual(claim(self.db)['id'], command)
        self.assertIsNone(claim(self.db))
        self.assertEqual(self.db.execute('SELECT attempts FROM jobs WHERE kind="codex"').fetchone()[0], 0)
        providers.resume(self.db, 'codex:default')
        self.assertEqual(claim(self.db)['kind'], 'codex')

    def test_provider_signal_ignores_model_prose_and_handles_typed_errors(self):
        self.assertIsNone(providers.classify('{"type":"item.completed","item":{"text":"insufficient quota"}}'))
        for code, category in [('insufficient_quota', 'quota'), ('authentication_error', 'auth'), ('rate_limit_error', 'throttle'), ('server_error', 'outage')]:
            self.assertEqual(providers.classify(json.dumps({'type': 'turn.failed', 'error': {'code': code}})), category)
        self.assertEqual(providers.classify('{"type":"error","message":"You\'ve hit your usage limit."}'), 'quota')

    def test_cooldown_expires_and_other_account_is_not_blocked(self):
        providers.record(self.db, {}, 'throttle', '429')
        self.assertTrue(providers.blocked(self.db, {}))
        self.assertFalse(providers.blocked(self.db, {'provider_key': 'different'}))
        with patch('always_on_agent.providers.time.time', return_value=10**12):
            self.assertFalse(providers.blocked(self.db, {}))

    def test_provider_error_does_not_auto_repeat_uncertain_effects(self):
        ident = enqueue(self.db, 'codex', {'prompt': 'x', 'isolate': False}, self.repo)
        error = lifecycle.ExecutionError('Exit 1\n{"type":"error","code":"rate_limit_error"}', 1)
        with patch('always_on_agent.cli.execute', side_effect=error):
            lifecycle.process(self.db, claim(self.db), self.stop)
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?', (ident,)).fetchone()[0], 'needs_review')
        self.assertTrue(providers.blocked(self.db, {}))

    def test_venvs_are_fresh_but_download_cache_is_shared(self):
        from always_on_agent import contracts
        (self.repo / 'agent-contract.toml').write_text('venv = true\nsetup = [["{python}", "-c", "import sys; assert sys.prefix != sys.base_prefix"]]\n')
        self.commit()
        _, job = self.task()
        env1, python1, path1 = contracts.setup(self.db, job, Path(job['cwd']), self.stop)
        env2, python2, path2 = contracts.setup(self.db, job, Path(job['cwd']), self.stop)
        self.assertNotEqual(path1, path2)
        self.assertEqual(env1['PIP_CACHE_DIR'], env2['PIP_CACHE_DIR'])
        self.assertNotEqual(python1, python2)
        (path1 / 'contaminated').write_text('x')
        self.assertFalse((path2 / 'contaminated').exists())
        self.assertEqual(env1['VIRTUAL_ENV'], str(path1))

    def test_provider_block_still_allows_local_saved_verification(self):
        ident = enqueue(self.db, 'command', {'argv': [sys.executable, '-c', 'pass'], 'check': [sys.executable, '-c', 'pass']}, self.repo)
        job = claim(self.db)
        finish(self.db, job, None, 'done', hold=True)
        with self.db:
            self.db.execute("UPDATE jobs SET kind='codex',status='pending' WHERE id=?", (ident,))
        providers.record(self.db, {}, 'quota', 'quota')
        self.assertEqual(claim(self.db)['resume_phase'], 'verify')

    def test_safe_provider_retries_obey_attempt_cap(self):
        ident = enqueue(self.db, 'codex', {'prompt': 'x', 'isolate': False, 'retry_policy': 'safe'}, self.repo, retries=0)
        error = lifecycle.ExecutionError('Exit 1\n{"type":"error","code":"server_error"}', 1)
        with patch('always_on_agent.cli.execute', side_effect=error):
            lifecycle.process(self.db, claim(self.db), self.stop)
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?', (ident,)).fetchone()[0], 'needs_review')

    def test_explicit_reverification_uses_new_fresh_receipt(self):
        _, job = self.task()
        self.save(job)
        self.stop.set()
        self.assertEqual(verification.verify(self.db, job, self.stop)['category'], 'verification_interrupted')
        self.stop.clear()
        job['_verification_key'] = 'operator-reviewed-rerun'
        self.assertEqual(verification.verify(self.db, job, self.stop)['verdict'], 'accepted')

    def test_missing_patch_supersedes_primary_acceptance(self):
        from always_on_agent.cli import check_attempt
        _, job = self.task()
        self.save(job)
        self.assertEqual(check_attempt(self.db, job, self.stop)['verdict'], 'accepted')
        path = self.db.execute('SELECT path FROM artifact_revisions').fetchone()[0]
        Path(path).unlink()
        self.assertEqual(verification.verify(self.db, job, self.stop)['category'], 'artifact_failure')
        self.assertEqual(self.db.execute('SELECT verdict FROM evaluations ORDER BY id DESC LIMIT 1').fetchone()[0], 'inconclusive')

    def test_changed_file_limit_is_enforced(self):
        (self.repo / 'agent-contract.toml').write_text('max_changed_files = 1\n')
        self.commit()
        _, job = self.task()
        (Path(job['cwd']) / 'extra.txt').write_text('x')
        self.save(job)
        self.assertIn('Changed-file limit', verification.verify(self.db, job, self.stop)['output'])

    def test_pinned_test_exception_allows_reviewed_test_edit(self):
        (self.repo / 'agent-contract.toml').write_text('allow_test_changes = ["tests/test_app.py"]\n')
        self.commit()
        _, job = self.task()
        (Path(job['cwd']) / 'tests/test_app.py').write_text('assert 1 == 1\n')
        self.save(job)
        self.assertEqual(verification.verify(self.db, job, self.stop)['verdict'], 'accepted')


if __name__ == '__main__':
    unittest.main()

import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from always_on_agent import memory, evaluation
from always_on_agent.cli import connect, enqueue, claim, finish, check_attempt, metrics, evaluate
from always_on_agent.operations import backup, prune


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / 'jobs.db'
        self.db = connect(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def job(self, payload=None):
        enqueue(self.db, 'command', payload or {'argv': ['true']}, self.root, retries=0)
        return claim(self.db)

    def test_memory_lifecycle_and_scope(self):
        ident = memory.add(self.db, self.root, 'Retry requests with capped backoff', 'Reviewed design')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry requests'), [])
        memory.change(self.db, ident, 'approve', 'human')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry')[0]['id'], ident)
        self.assertEqual(memory.retrieve(self.db, self.root.parent, 'retry'), [])
        self.assertEqual(memory.retrieve(self.db, self.root, 'unrelated'), [])
        memory.change(self.db, ident, 'invalidate', 'human')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])
        memory.change(self.db, ident, 'forget', 'human')
        self.assertEqual(self.db.execute('SELECT text FROM lessons').fetchone()[0], '')

    def test_expiry_revision_and_rejected_source(self):
        job = self.job()
        finish(self.db, job, None, 'done')
        with patch('always_on_agent.memory.revision', return_value='abc'):
            ident = memory.add(self.db, self.root, 'Retry failed requests', 'attempt', job['attempt_id'])
            with self.assertRaises(ValueError):
                memory.change(self.db, ident, 'approve', 'human')
            evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'check')
            memory.change(self.db, ident, 'approve', 'human')
            self.assertTrue(memory.retrieve(self.db, self.root, 'retry'))
            evaluate(self.db, job['attempt_id'], 'rejected', 'human', 'regression')
            self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])
            evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'fixed')
            with patch('always_on_agent.memory.revision', return_value='def'):
                self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])
            with patch('time.time', return_value=time.time() + 31 * 86400):
                self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])

    def test_context_budget_no_memory_and_provenance(self):
        ident = memory.add(self.db, self.root, 'Retry failed requests', 'checked')
        memory.change(self.db, ident, 'approve', 'human')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry', budget=1), [])
        (self.root / 'PROJECT.md').write_text('Project objective')
        job = self.job({'prompt': 'retry requests', 'no_memory': True})
        prompt = memory.context(self.db, job)
        self.assertIn('Project objective', prompt)
        self.assertNotIn('Retry failed requests', prompt)
        row = self.db.execute('SELECT * FROM contexts').fetchone()
        self.assertEqual(json.loads(row['lesson_ids']), [])
        self.assertEqual(len(row['digest']), 64)

    def test_checker_accepts_and_rejects_independently(self):
        for script, expected in [('assert 2+2==4', 'accepted'), ('raise AssertionError("broken")', 'rejected')]:
            job = self.job({'argv': ['true'], 'check': [sys.executable, '-c', script], 'check_timeout': 2})
            finish(self.db, job, None, 'execution passed')
            check_attempt(self.db, job, threading.Event())
            row = self.db.execute('SELECT verdict FROM checks WHERE attempt_id=?', (job['attempt_id'],)).fetchone()
            self.assertEqual(row[0], expected)
        result = metrics(self.db)
        self.assertEqual(result['execution_successes'], 2)
        self.assertEqual(result['accepted_attempts'], 1)

    def test_usage_parsing_and_explicit_cost(self):
        job = self.job()
        stream = io.BytesIO(b'not json\n[]\n{"type":"turn.completed","usage":{"input_tokens":12,"cached_input_tokens":4,"output_tokens":3}}\n')
        evaluation.parse_usage(self.db, job['attempt_id'], stream)
        self.assertIsNone(metrics(self.db)['recorded_cost_usd'])
        evaluation.receipt(self.db, job['attempt_id'], 'billing receipt', cost_usd=.25)
        result = metrics(self.db)
        self.assertEqual(result['input_tokens'], 12)
        self.assertEqual(result['recorded_cost_usd'], .25)
        with self.assertRaises(ValueError):
            evaluation.receipt(self.db, job['attempt_id'], 'bad', cost_usd=float('nan'))

    def test_failure_and_recovery_events_are_deduplicated(self):
        job = self.job()
        with self.db:
            evaluation.transition(self.db, job, None)
            evaluation.transition(self.db, job, 'offline')
            evaluation.transition(self.db, job, 'still offline')
            evaluation.transition(self.db, job, None)
            evaluation.transition(self.db, job, None)
        self.assertEqual([r[0] for r in self.db.execute('SELECT kind FROM events')], ['failure', 'recovery'])

    def test_redaction(self):
        text = memory.redact('API_KEY=private password=secret Authorization: Bearer abc123 {"api_key": "json-secret"}')
        self.assertNotIn('private', text)
        self.assertNotIn('secret', text)
        self.assertNotIn('abc123', text)
        self.assertNotIn('json-secret', text)

    def test_backup_prune_preserves_referenced_history_and_queue(self):
        old = self.job()
        finish(self.db, old, None, 'old output')
        pinned = self.job()
        finish(self.db, pinned, None, 'pinned output')
        memory.add(self.db, self.root, 'Lesson', 'source', pinned['attempt_id'])
        enqueue(self.db, 'command', {'argv': ['true']}, self.root)
        # Advance the maintenance clock rather than mutating append-only outcomes.
        with patch('time.time', return_value=time.time() + 3 * 86400):
            result = prune(self.db, self.path, 1, self.root / 'archive.db')
        self.assertEqual(result['removed_attempts'], 1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0], 1)
        saved = sqlite3.connect(result['archive'])
        self.assertEqual(saved.execute('SELECT COUNT(*) FROM attempts').fetchone()[0], 2)
        saved.close()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute('DELETE FROM attempts')
        with self.assertRaises(ValueError):
            backup(self.db, self.root / 'archive.db')

    def test_old_downtime_does_not_permanently_fail_seven_day_target(self):
        from always_on_agent.operations import status
        now = time.time()
        start = now - 7 * 86400
        with self.db:
            ident = self.db.execute('INSERT INTO worker_runs(pid,started,heartbeat) VALUES(?,?,?)', (123, start, now)).lastrowid
            self.db.executemany('INSERT INTO heartbeats(run_id,observed) VALUES(?,?)',
                                [(ident, start - 3600)] + [(ident, start + i * 60) for i in range(10081)])
        with patch('time.time', return_value=now):
            self.assertTrue(status(self.db)['seven_day_target_met'])
        with patch('time.time', return_value=now + 120):
            self.assertFalse(status(self.db)['seven_day_target_met'])

    def test_pruned_attempt_ids_are_not_reused(self):
        first = self.job()
        finish(self.db, first, None, 'done')
        with patch('time.time', return_value=time.time() + 3 * 86400):
            prune(self.db, self.path, 1, self.root / 'archive.db')
        next_job = self.job()
        self.assertGreater(next_job['attempt_id'], first['attempt_id'])



class OperationalIntegrationTests(unittest.TestCase):
    def test_real_crashes_http_outages_and_process_cleanup(self):
        from always_on_agent.probes import probe
        with tempfile.TemporaryDirectory() as root:
            result = probe(Path(root) / 'probe')
            self.assertTrue(result['passed'])
            self.assertEqual(len(result['crash_restarts']), 3)
            self.assertEqual(len(result['http_transitions']), 3)
            self.assertTrue(result['shutdown']['child_stopped'])

    def test_revision_changes_when_tracked_or_untracked_files_change(self):
        import subprocess
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(['git', 'init', '-q', root], check=True)
            path = Path(root) / 'file.txt'
            path.write_text('original')
            subprocess.run(['git', '-C', root, 'add', '.'], check=True)
            subprocess.run(['git', '-C', root, '-c', 'user.name=test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'fixture'], check=True)
            original = memory.revision(root)
            path.write_text('changed')
            changed = memory.revision(root)
            self.assertNotEqual(original, changed)
            (Path(root) / 'new.txt').write_text('new')
            self.assertNotEqual(changed, memory.revision(root))

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from always_on_agent.cli import claim, connect, enqueue, evaluate, finish, history, metrics, run


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'queue.db'
        self.db = connect(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add(self):
        return enqueue(self.db, 'command', {'retry_policy': 'safe', 'argv': ['true']}, self.tmp.name,
                       acceptance='Output passes independent check')

    def test_retry_preserves_attempts_and_criteria(self):
        self.add()
        first = claim(self.db)
        finish(self.db, first, 'failure', 'first output')
        with self.db:
            self.db.execute('UPDATE jobs SET due=0')
        second = claim(self.db)
        finish(self.db, second, None, 'second output')
        rows = history(self.db)
        self.assertEqual([r['status'] for r in rows], ['failed', 'succeeded'])
        self.assertEqual([r['output'] for r in rows], ['first output', 'second output'])
        self.assertEqual(rows[0]['acceptance'], 'Output passes independent check')
        self.assertEqual(metrics(self.db)['accepted_attempts'], 0)
        self.assertIsNone(metrics(self.db)['acceptance_rate'])

    def test_review_corrections_preserve_history(self):
        self.add()
        job = claim(self.db)
        with self.assertRaises(ValueError):
            evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'check')
        finish(self.db, job, None, 'done')
        evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'tests passed', intervention_minutes=5)
        evaluate(self.db, job['attempt_id'], 'rejected', 'human', 'regression found', intervention_minutes=8)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM evaluations').fetchone()[0], 2)
        self.assertEqual(history(self.db)[0]['verdict'], 'rejected')
        self.assertEqual(metrics(self.db)['acceptance_rate'], 0)
        self.assertEqual(metrics(self.db)['reported_intervention_minutes'], 8)
        with self.assertRaises(ValueError):
            evaluate(self.db, job['attempt_id'], 'accepted', 'human', ' ')
        with self.assertRaises(ValueError):
            evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'check', intervention_minutes=float('nan'))

    def test_history_is_append_only(self):
        self.add()
        job = claim(self.db)
        finish(self.db, job, None, 'done')
        evaluate(self.db, job['attempt_id'], 'accepted', 'human', 'check')
        for table in ('attempts', 'outcomes', 'evaluations'):
            for statement in (f'DELETE FROM {table}', f'UPDATE {table} SET {"id=id" if table != "outcomes" else "attempt_id=attempt_id"}'):
                with self.assertRaises(sqlite3.IntegrityError):
                    with self.db:
                        self.db.execute(statement)

    def test_restart_records_interruption_once(self):
        self.add()
        claim(self.db)
        stop = threading.Event()
        stop.set()
        run(self.db, self.path, stop)
        run(self.db, self.path, stop)
        rows = history(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['status'], 'interrupted')
        self.assertIsNotNone(claim(self.db))

    def test_old_database_migration_preserves_jobs(self):
        old_path = Path(self.tmp.name) / 'old.db'
        old = sqlite3.connect(old_path)
        old.execute('''CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
            cwd TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            due REAL NOT NULL, interval REAL, timeout REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
            last_error TEXT, last_output TEXT, updated REAL NOT NULL)''')
        old.execute("INSERT INTO jobs(kind,payload,cwd,due,timeout,max_attempts,updated) VALUES('command','{}','/',0,1,1,0)")
        old.commit()
        old.close()
        migrated = connect(old_path)
        try:
            self.assertEqual(migrated.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)
            self.assertIsNone(migrated.execute('SELECT acceptance FROM jobs').fetchone()[0])
            self.assertEqual(history(migrated), [])
            self.assertEqual(migrated.execute('PRAGMA foreign_keys').fetchone()[0], 1)
        finally:
            migrated.close()

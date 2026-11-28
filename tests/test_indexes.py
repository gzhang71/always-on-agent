import sqlite3
import tempfile
import unittest
from pathlib import Path

from always_on_agent.cli import connect


class IndexMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / 'jobs.db'

    def tearDown(self):
        self.temporary.cleanup()

    def create_legacy_database(self):
        db = sqlite3.connect(self.path)
        db.executescript("""
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                cwd TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                due REAL NOT NULL, interval REAL, timeout REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
                last_error TEXT, last_output TEXT, updated REAL NOT NULL);
            CREATE TABLE attempts (
                id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
                started REAL NOT NULL, acceptance TEXT);
            CREATE TABLE outcomes (
                attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id),
                finished REAL NOT NULL, status TEXT NOT NULL,
                error TEXT, output TEXT NOT NULL);
            CREATE TABLE evaluations (
                id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
                created REAL NOT NULL, verdict TEXT NOT NULL, reviewer TEXT NOT NULL,
                evidence TEXT NOT NULL, notes TEXT NOT NULL,
                intervention_minutes REAL NOT NULL);
            INSERT INTO jobs VALUES
                (7, 'command', '{}', '/tmp', 'running', 10, NULL, 30, 1, 3, NULL, NULL, 9);
            INSERT INTO attempts VALUES (11, 7, 8, NULL);
            INSERT INTO evaluations VALUES
                (13, 11, 9, 'accepted', 'reviewer', 'evidence', '', 0);
        """)
        db.commit()
        db.close()

    def assert_uses_index_search(self, db, sql, parameters, index):
        details = [row[3] for row in db.execute('EXPLAIN QUERY PLAN ' + sql, parameters)]
        self.assertTrue(
            any('SEARCH' in detail and index in detail for detail in details),
            f'expected an index search using {index}, got {details}',
        )
        self.assertFalse(
            any(detail.startswith('SCAN ') and index.split('_')[0] in detail for detail in details),
            f'expected no full table scan, got {details}',
        )

    def test_additive_index_migration_preserves_existing_data(self):
        self.create_legacy_database()

        db = connect(self.path)
        try:
            self.assertEqual(tuple(db.execute('SELECT id, status FROM jobs').fetchone()), (7, 'running'))
            self.assertEqual(tuple(db.execute('SELECT id, job_id FROM attempts').fetchone()), (11, 7))
            self.assertEqual(tuple(db.execute('SELECT id, verdict FROM evaluations').fetchone()), (13, 'accepted'))
            indexes = {
                row[0]
                for row in db.execute("SELECT name FROM sqlite_schema WHERE type='index'")
            }
            self.assertTrue({
                'jobs_due_claim',
                'attempts_job_latest',
                'evaluations_attempt_latest',
            }.issubset(indexes))
        finally:
            db.close()

    def test_operational_lookups_use_index_searches(self):
        self.create_legacy_database()
        db = connect(self.path)
        try:
            self.assert_uses_index_search(
                db,
                "SELECT * FROM jobs WHERE status='pending' AND due<=? ORDER BY due,id LIMIT 1",
                (20,),
                'jobs_due_claim',
            )
            self.assert_uses_index_search(
                db,
                """SELECT a.id FROM attempts a JOIN jobs j ON j.id=a.job_id
                    WHERE j.status='running'
                    AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id)""",
                (),
                'attempts_job_latest',
            )
            self.assert_uses_index_search(
                db,
                """SELECT a.id, e.verdict FROM attempts a
                    LEFT JOIN evaluations e ON e.id=(
                        SELECT MAX(id) FROM evaluations WHERE attempt_id=a.id)
                    WHERE (? IS NULL OR a.job_id=?) ORDER BY a.id""",
                (None, None),
                'evaluations_attempt_latest',
            )
        finally:
            db.close()


if __name__ == '__main__':
    unittest.main()

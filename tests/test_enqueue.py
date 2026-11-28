from pathlib import Path
import tempfile
import unittest

from always_on_agent.cli import connect, enqueue


class EnqueueValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = connect(Path(self.tmp.name) / 'jobs.db')

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def enqueue(self, **kwargs):
        return enqueue(self.db, 'command', {'argv': ['true']}, self.tmp.name, **kwargs)

    def assert_invalid_without_job(self, **kwargs):
        before = self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
        with self.assertRaises(ValueError):
            self.enqueue(**kwargs)
        after = self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
        self.assertEqual(after, before)

    def test_timeout_must_be_finite_and_positive(self):
        for value in (0, -1, float('inf'), float('-inf'), float('nan'), True, '1'):
            with self.subTest(value=value):
                self.assert_invalid_without_job(timeout=value)

    def test_delay_must_be_finite_and_nonnegative(self):
        for value in (-1, float('inf'), float('-inf'), float('nan'), True, '0'):
            with self.subTest(value=value):
                self.assert_invalid_without_job(delay=value)

    def test_interval_must_be_none_or_finite_and_positive(self):
        for value in (0, -1, float('inf'), float('-inf'), float('nan'), True, '1'):
            with self.subTest(value=value):
                self.assert_invalid_without_job(interval=value)

    def test_retries_must_be_nonnegative_integer_and_not_bool(self):
        for value in (-1, 1.0, float('inf'), float('nan'), True, '1'):
            with self.subTest(value=value):
                self.assert_invalid_without_job(retries=value)

    def test_boundary_values_are_accepted(self):
        ident = self.enqueue(timeout=0.1, delay=0, interval=None, retries=0)
        self.assertIsInstance(ident, int)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()

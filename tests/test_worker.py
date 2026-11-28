import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from always_on_agent.cli import claim, connect, enqueue, execute, finish, run


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'jobs.db'
        self.db = connect(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add(self, **kwargs):
        return enqueue(self.db, 'command', {'retry_policy': 'safe', 'argv': [sys.executable, '-c', 'print("hello")']}, self.tmp.name, **kwargs)

    def test_persistence_and_exclusive_claim(self):
        self.add()
        other = connect(self.path)
        self.assertIsNotNone(claim(other))
        self.assertIsNone(claim(self.db))
        other.close()

    def test_execution_and_completion(self):
        self.add()
        job = claim(self.db)
        output = execute(job, threading.Event())
        finish(self.db, job, None, output)
        row = self.db.execute('SELECT * FROM jobs').fetchone()
        self.assertEqual(row['status'], 'succeeded')
        self.assertIn('hello', row['last_output'])

    def test_retry_then_failure(self):
        self.add(retries=1)
        job = claim(self.db)
        finish(self.db, job, 'broken', '')
        self.assertIsNone(claim(self.db))
        with self.db:
            self.db.execute('UPDATE jobs SET due=0')
        job = claim(self.db)
        self.assertEqual(job['attempts'], 2)
        finish(self.db, job, 'broken', '')
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 'failed')

    def test_recurring_job_resets_attempts(self):
        self.add(interval=60, retries=0)
        job = claim(self.db)
        finish(self.db, job, 'unhealthy', '')
        row = self.db.execute('SELECT * FROM jobs').fetchone()
        self.assertEqual(row['status'], 'pending')
        self.assertEqual(row['attempts'], 0)
        self.assertEqual(row['last_error'], 'unhealthy')
        self.assertIsNone(claim(self.db))

    def test_timeout(self):
        self.add(timeout=0.1)
        job = claim(self.db)
        job['payload'] = json.dumps({'retry_policy': 'safe', 'argv': [sys.executable, '-c', 'import time; time.sleep(10)']})
        with self.assertRaises(TimeoutError):
            execute(job, threading.Event())

    def test_http_success_and_failure(self):
        self.add()
        job = claim(self.db)
        job['kind'] = 'http'
        job['payload'] = json.dumps({'url': 'https://example.com/health'})
        response = MagicMock()
        response.__enter__.return_value.status = 200
        with patch('urllib.request.urlopen', return_value=response):
            self.assertIn('HTTP 200', execute(job, threading.Event()))
        with patch('urllib.request.urlopen', side_effect=OSError('offline')):
            with self.assertRaises(OSError):
                execute(job, threading.Event())

    def test_codex_invocation(self):
        self.add()
        job = claim(self.db)
        job['kind'] = 'codex'
        job['payload'] = json.dumps({'prompt': 'Fix tests'})
        process = MagicMock()
        process.poll.return_value = 0
        process.returncode = 0
        with patch('subprocess.Popen', return_value=process) as launch:
            with patch('always_on_agent.cli.terminate'):
                execute(job, threading.Event())
        self.assertEqual(launch.call_args.args[0][2:], ['codex', 'exec', '--json', '--', 'Fix tests'])
        self.assertEqual(launch.call_args.kwargs['cwd'], str(Path(self.tmp.name).resolve()))

    def test_crash_recovery(self):
        self.add()
        claim(self.db)
        stop = threading.Event()
        stop.set()
        run(self.db, self.path, stop)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 'pending')


if __name__ == '__main__':
    unittest.main()

from pathlib import Path
import tempfile
import unittest

from always_on_agent import evaluation
from always_on_agent.cli import claim, connect, enqueue


class ReceiptDeduplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = connect(self.root / 'jobs.db')
        enqueue(self.db, 'command', {'argv': ['true']}, self.root, retries=0)
        self.attempt_id = claim(self.db)['attempt_id']

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_duplicate_measured_cost_for_attempt_and_source_is_rejected(self):
        evaluation.receipt(self.db, self.attempt_id, 'provider-invoice', cost_usd=0.25)

        with self.assertRaisesRegex(ValueError, 'already recorded'):
            evaluation.receipt(self.db, self.attempt_id, 'provider-invoice', cost_usd=0.25)

        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM usage').fetchone()[0], 1)

    def test_token_only_codex_json_receipts_remain_additive(self):
        evaluation.receipt(self.db, self.attempt_id, 'codex-json', input_tokens=10)
        evaluation.receipt(self.db, self.attempt_id, 'codex-json', output_tokens=4)

        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM usage').fetchone()[0], 2)

    def test_distinct_cost_sources_remain_additive(self):
        evaluation.receipt(self.db, self.attempt_id, 'provider-invoice', cost_usd=0.25)
        evaluation.receipt(self.db, self.attempt_id, 'cloud-billing', cost_usd=0.25)

        rows = self.db.execute('SELECT source FROM usage ORDER BY id').fetchall()
        self.assertEqual([row[0] for row in rows], ['provider-invoice', 'cloud-billing'])


if __name__ == '__main__':
    unittest.main()

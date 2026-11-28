import json
from pathlib import Path
import tempfile
import unittest

from always_on_agent.benchmark import compare


class BenchmarkComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def report(self, memory, results):
        return {
            'suite': 'synthetic-python-v1',
            'mode': 'agent',
            'memory': memory,
            'model': 'test-model',
            'results': results,
            'metrics': {
                'execution_seconds': 1.5 if memory == 'off' else 1.0,
                'input_tokens': 100 if memory == 'off' else 80,
            },
        }

    def write_pair(self, before_results, after_results):
        before = self.root / 'before.json'
        after = self.root / 'after.json'
        before.write_text(json.dumps(self.report('off', before_results)))
        after.write_text(json.dumps(self.report('on', after_results)))
        return before, after

    def test_compare_preserves_matched_memory_reports(self):
        before, after = self.write_pair(
            [{'name': 'dedupe', 'verdict': 'rejected'}, {'name': 'chunks', 'verdict': 'accepted'}],
            [{'name': 'dedupe', 'verdict': 'accepted'}, {'name': 'chunks', 'verdict': 'accepted'}],
        )

        result = compare(before, after)

        self.assertEqual(result['tasks'], 2)
        self.assertEqual(result['acceptance_without_memory'], 0.5)
        self.assertEqual(result['acceptance_with_memory'], 1.0)
        self.assertEqual(result['acceptance_delta'], 0.5)
        self.assertEqual(result['execution_seconds_without_memory'], 1.5)
        self.assertEqual(result['execution_seconds_with_memory'], 1.0)
        self.assertEqual(result['input_tokens_without_memory'], 100)
        self.assertEqual(result['input_tokens_with_memory'], 80)

    def test_compare_rejects_nonlist_results_and_malformed_values(self):
        for malformed in ({'name':'x'},[{'name':[],'verdict':'accepted'}],[{'name':'x','verdict':'unknown'}]):
            before,after=self.write_pair(malformed,malformed)
            with self.assertRaises(ValueError):compare(before,after)

    def test_compare_rejects_empty_results(self):
        before, after = self.write_pair([], [])
        with self.assertRaises(ValueError):
            compare(before, after)

    def test_compare_rejects_duplicate_fixture_names(self):
        duplicated = [{'name': 'dedupe', 'verdict': 'accepted'},
                      {'name': 'dedupe', 'verdict': 'rejected'}]
        before, after = self.write_pair(duplicated, duplicated)
        with self.assertRaises(ValueError):
            compare(before, after)

    def test_compare_rejects_missing_required_result_fields(self):
        for malformed in ({'verdict': 'accepted'}, {'name': 'dedupe'}):
            with self.subTest(malformed=malformed):
                before, after = self.write_pair([malformed], [malformed])
                with self.assertRaises(ValueError):
                    compare(before, after)


if __name__ == '__main__':
    unittest.main()

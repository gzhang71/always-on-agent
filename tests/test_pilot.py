import unittest

from always_on_agent.pilot import decide


class PilotDecisionValidationTests(unittest.TestCase):
    def cases(self):
        cases = []
        for task, split in (('dev-task', 'development'), ('heldout-task', 'heldout')):
            for variant in ('baseline', 'candidate'):
                cases.append({'task': task, 'split': split, 'variant': variant,
                              'verdict': 'accepted', 'reported_tokens': 100,
                              'usage_known': True})
        cases[2]['verdict'] = 'rejected'
        return cases

    def test_task_cannot_belong_to_multiple_splits(self):
        cases = self.cases()
        cases[2]['task'] = cases[0]['task']
        cases[3]['task'] = cases[0]['task']

        result = decide(cases)

        self.assertFalse(result['eligible'])
        self.assertEqual(result['reason'], 'Malformed evaluation cases')

    def test_usage_known_must_be_boolean(self):
        for malformed in (1, 0, 'true', None):
            with self.subTest(usage_known=malformed):
                cases = self.cases()
                cases[0]['usage_known'] = malformed

                result = decide(cases)

                self.assertFalse(result['eligible'])
                self.assertEqual(result['reason'], 'Malformed evaluation cases')

    def test_legitimate_matched_quality_improvement_remains_eligible(self):
        result = decide(self.cases())

        self.assertTrue(result['eligible'])
        self.assertEqual(result['scores']['heldout'], {'baseline': 0, 'candidate': 1})


if __name__ == '__main__':
    unittest.main()

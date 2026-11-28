import json
from pathlib import Path
import tempfile
import unittest

from always_on_agent import memory
from always_on_agent.cli import connect


class MemoryBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = connect(self.root / 'jobs.db')

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add_lesson(self, text):
        ident = memory.add(self.db, self.root, text, 'Reviewed evidence')
        memory.change(self.db, ident, 'approve', 'reviewer')
        return ident

    def test_budget_includes_list_brackets_at_exact_boundary(self):
        ident = self.add_lesson('Alpha retry guidance')
        lesson = memory.retrieve(self.db, self.root, 'alpha', budget=100_000)
        exact_budget = len(json.dumps(lesson))

        self.assertEqual(memory.retrieve(self.db, self.root, 'alpha', budget=exact_budget), lesson)
        self.assertEqual(memory.retrieve(self.db, self.root, 'alpha', budget=exact_budget - 1), [])
        self.assertEqual(memory.retrieve(self.db, self.root, 'alpha', budget=2), [])
        self.assertEqual(lesson[0]['id'], ident)

    def test_budget_includes_separator_between_lessons(self):
        first = self.add_lesson('Alpha beta retry guidance')
        second = self.add_lesson('Alpha fallback guidance')
        lessons = memory.retrieve(self.db, self.root, 'alpha beta', limit=2, budget=100_000)
        exact_budget = len(json.dumps(lessons))

        at_boundary = memory.retrieve(self.db, self.root, 'alpha beta', limit=2, budget=exact_budget)
        below_boundary = memory.retrieve(self.db, self.root, 'alpha beta', limit=2, budget=exact_budget - 1)

        self.assertEqual([item['id'] for item in at_boundary], [first, second])
        self.assertEqual([item['id'] for item in below_boundary], [first])
        self.assertLessEqual(len(json.dumps(at_boundary)), exact_budget)
        self.assertLessEqual(len(json.dumps(below_boundary)), exact_budget - 1)


if __name__ == '__main__':
    unittest.main()

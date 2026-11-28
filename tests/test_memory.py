from pathlib import Path
import tempfile
import unittest

from always_on_agent import memory
from always_on_agent.cli import connect


class MemoryAddBoundsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = connect(self.root / 'jobs.db')

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_exact_bounds_and_omitted_reuse_are_accepted(self):
        ident = memory.add(self.db, self.root, 't' * 4000, 'e' * 4000, reuse='r' * 2000)
        row = self.db.execute('SELECT text,evidence,reuse FROM lessons WHERE id=?', (ident,)).fetchone()
        self.assertEqual((len(row['text']), len(row['evidence']), len(row['reuse'])), (4000, 4000, 2000))

        ident = memory.add(self.db, self.root, 'lesson', 'evidence')
        self.assertIsNone(self.db.execute('SELECT reuse FROM lessons WHERE id=?', (ident,)).fetchone()['reuse'])

    def test_revalidation_does_not_silently_truncate_evidence(self):
        ident=memory.add(self.db,self.root,'claim','original evidence')
        with self.assertRaises(ValueError):memory.revalidate(self.db,ident,'reviewer','e'*4001)
        self.assertEqual(self.db.execute('SELECT evidence FROM lessons WHERE id=?',(ident,)).fetchone()[0],'original evidence')

    def test_oversized_fields_are_rejected_without_candidate_write(self):
        cases = (
            {'text': 't' * 4001, 'evidence': 'evidence'},
            {'text': 'lesson', 'evidence': 'e' * 4001},
            {'text': 'lesson', 'evidence': 'evidence', 'reuse': 'r' * 2001},
        )
        for fields in cases:
            with self.subTest(field=next(key for key, value in fields.items() if len(value) > 4000 or key == 'reuse')):
                before = self.db.execute('SELECT COUNT(*) FROM lessons').fetchone()[0]
                with self.assertRaises(ValueError):
                    memory.add(self.db, self.root, **fields)
                self.assertEqual(self.db.execute('SELECT COUNT(*) FROM lessons').fetchone()[0], before)
                self.assertEqual(self.db.execute('SELECT COUNT(*) FROM memory_events').fetchone()[0], before)


if __name__ == '__main__':
    unittest.main()

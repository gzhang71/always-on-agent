from pathlib import Path
import tempfile
import unittest

from always_on_agent.cli import connect,enqueue,claim
from always_on_agent.evaluation import receipt


class ReceiptFieldTests(unittest.TestCase):
    def test_invalid_costs_and_unknown_fields_do_not_create_receipts(self):
        with tempfile.TemporaryDirectory() as root:
            db=connect(Path(root)/'db')
            try:
                enqueue(db,'command',{'argv':['true']},root)
                ident=claim(db)['attempt_id']
                for values in ({'cost_usd':True},{'cost_usd':'0.1'},{'cost_usd':-1},{'cost_usd':float('inf')},{'unknown_tokens':1}):
                    with self.subTest(values=values),self.assertRaises(ValueError):receipt(db,ident,'invalid',**values)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM usage').fetchone()[0],0)
                receipt(db,ident,'valid',cost_usd=0,input_tokens=0,output_tokens=1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM usage').fetchone()[0],1)
            finally:db.close()

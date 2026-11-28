import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from always_on_agent import harness, lifecycle, memory
from always_on_agent.cli import connect, enqueue, claim, history
from always_on_agent.pilot import decide, adopt_report


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = connect(self.root / 'jobs.db')
        binary = self.root / 'bin'
        binary.mkdir()
        fake = binary / 'codex'
        fake.write_text(f'#!{sys.executable}\n' + '''import json,sys
from pathlib import Path
prompt=sys.argv[-1]
Path('result.txt').write_text('correct' if 'Exit code 1' in prompt else 'wrong')
print(json.dumps({'type':'item.completed','item':{'id':'tool1','type':'command_execution','command':'write result','status':'completed','exit_code':0}}))
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':10,'output_tokens':2}}))
''')
        fake.chmod(0o700)
        self.env = patch.dict(os.environ, {'PATH': str(binary) + os.pathsep + os.environ['PATH']})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.db.close()
        self.tmp.cleanup()

    def task(self, **options):
        payload = {'isolate': False, 'prompt': 'Write the correct result', 'repairs': 1,
                   'check': [sys.executable, '-c', "from pathlib import Path; assert Path('result.txt').read_text()=='correct'"]}
        payload.update(options)
        ident = enqueue(self.db, 'codex', payload, self.root, retries=0, timeout=3)
        return ident

    def test_repair_preserves_checker_and_reads_failure_memory(self):
        ident = self.task()
        first = claim(self.db)
        lifecycle.process(self.db, first, threading.Event())
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?', (ident,)).fetchone()[0], 'pending')
        second = claim(self.db)
        self.assertEqual(first['cycle_id'], second['cycle_id'])
        self.assertEqual(first['deadline'], second['deadline'])
        self.assertEqual(json.loads(first['payload'])['check'], json.loads(second['payload'])['check'])
        lifecycle.process(self.db, second, threading.Event())
        rows = history(self.db, ident)
        self.assertEqual([row['verdict'] for row in rows], ['rejected', 'accepted'])
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?', (ident,)).fetchone()[0], 'succeeded')
        reads = [json.loads(row[0]) for row in self.db.execute("SELECT detail FROM traces WHERE phase='memory'")]
        self.assertEqual([row['trigger'] for row in reads], ['task_start', 'after_failure'])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM traces WHERE phase='tool'").fetchone()[0], 2)

    def test_checker_infrastructure_error_does_not_trigger_repair(self):
        ident = self.task(check=['nonexistent-acceptance-checker'])
        job = claim(self.db)
        lifecycle.process(self.db, job, threading.Event())
        self.assertEqual(history(self.db, ident)[0]['verdict'], 'inconclusive')
        self.assertIsNone(claim(self.db))
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 'needs_review')
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0], 'active')

    def test_repair_cap_stops_repeated_rejection(self):
        ident = self.task(check=[sys.executable, '-c', 'raise SystemExit(1)'])
        for _ in range(2):
            lifecycle.process(self.db, claim(self.db), threading.Event())
        self.assertIsNone(claim(self.db))
        self.assertEqual(len(history(self.db, ident)), 2)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 'failed')

    def test_deadline_exhaustion_prevents_execution(self):
        self.task()
        job = claim(self.db)
        with self.db:
            self.db.execute('UPDATE cycles SET deadline=?', (time.time() - 1,))
        job['deadline'] = time.time() - 1
        lifecycle.process(self.db, job, threading.Event())
        self.assertFalse((self.root / 'result.txt').exists())
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0], 'budget_exhausted')

    def test_token_budget_stops_further_model_calls(self):
        self.task(max_tokens=1, repairs=2)
        lifecycle.process(self.db, claim(self.db), threading.Event())
        self.assertIsNone(claim(self.db))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM contexts').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0], 'task_result')

    def test_versions_are_pinned_and_permissions_not_editable(self):
        old_job = self.task()
        candidate = harness.propose(self.db, 1, {'instructions': 'Validate boundary cases'}, 'Failure evidence')
        with self.assertRaises(ValueError):
            harness.propose(self.db, 1, {'sandbox': 'danger-full-access'}, 'no')
        harness.adopt(self.db, candidate, str(self.root), 'reviewer', 'reviewed report')
        new_job = self.task()
        rows = {r['id']: json.loads(r['payload']) for r in self.db.execute('SELECT * FROM jobs')}
        self.assertEqual(rows[old_job]['harness_id'], 1)
        self.assertEqual(rows[new_job]['harness_id'], candidate)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute("UPDATE harnesses SET rationale='changed'")

    def test_dependency_memory_survives_unrelated_change_and_requires_reapproval(self):
        dependency = self.root / 'client.py'
        dependency.write_text('version one')
        ident = memory.add(self.db, self.root, 'Retry requests with backoff', 'verified', dependencies=['client.py'], reuse='Client tasks recur')
        memory.change(self.db, ident, 'approve', 'human')
        (self.root / 'README.md').write_text('unrelated')
        self.assertTrue(memory.retrieve(self.db, self.root, 'retry'))
        dependency.write_text('version two')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])
        memory.revalidate(self.db, ident, 'human', 'Checked new client version')
        self.assertEqual(memory.retrieve(self.db, self.root, 'retry'), [])
        memory.change(self.db, ident, 'approve', 'human')
        self.assertTrue(memory.retrieve(self.db, self.root, 'retry'))
        with self.assertRaises(ValueError):
            memory.add(self.db, self.root, 'bad', 'bad', dependencies=['../outside'])

    def test_unknown_usage_blocks_another_budgeted_attempt(self):
        fake = self.root / 'bin/codex'
        fake.write_text(f'#!{sys.executable}\nfrom pathlib import Path; Path("result.txt").write_text("wrong")\n')
        self.task(max_tokens=100, repairs=2)
        lifecycle.process(self.db, claim(self.db), threading.Event())
        self.assertIsNone(claim(self.db))
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0], 'task_result')
        detail = json.loads(self.db.execute("SELECT detail FROM traces WHERE phase='finish'").fetchone()[0])
        self.assertEqual(detail['budget_limit'], 'usage_unavailable')

    def test_changed_acceptance_file_is_not_accepted_or_repaired(self):
        checker = self.root / 'accept.py'
        checker.write_text('raise SystemExit(1)')
        ident = self.task(check=[sys.executable, 'accept.py'], check_files=['accept.py'])
        checker.write_text('raise SystemExit(0)')
        lifecycle.process(self.db, claim(self.db), threading.Event())
        self.assertEqual(history(self.db, ident)[0]['verdict'], 'inconclusive')
        self.assertEqual(self.db.execute('SELECT repairs FROM cycles').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 'needs_review')
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0], 'active')

    def test_pruning_preserves_active_cycle_budget_evidence(self):
        from always_on_agent.operations import prune
        self.task()
        first = claim(self.db)
        lifecycle.process(self.db, first, threading.Event())
        with patch('time.time', return_value=time.time()+3*86400):
            result = prune(self.db, self.root/'jobs.db', 1, self.root/'archive.db')
        self.assertEqual(result['removed_attempts'], 0)
        self.assertEqual(lifecycle.token_usage(self.db, first['cycle_id']), 12)



class PilotGateTests(unittest.TestCase):
    def cases(self, candidate_heldout='accepted'):
        return [dict(task=split, split=split, variant=variant, verdict=(candidate_heldout if split=='heldout' and variant=='candidate' else 'accepted'),
                     reported_tokens=100, usage_known=True)
                for split in ('development', 'heldout') for variant in ('baseline', 'candidate')]

    def test_equal_scores_do_not_justify_adoption(self):
        self.assertFalse(decide(self.cases())['eligible'])

    def test_heldout_regression_blocks_development_gain(self):
        cases = self.cases('rejected')
        cases[0]['verdict'] = 'rejected'
        self.assertFalse(decide(cases)['eligible'])

    def test_measured_token_reduction_can_qualify_without_quality_loss(self):
        cases = self.cases()
        for case in cases:
            if case['variant'] == 'candidate':
                case['reported_tokens'] = 80
        self.assertTrue(decide(cases)['eligible'])
        cases[-1]['usage_known'] = False
        self.assertFalse(decide(cases)['eligible'])

    def test_adoption_rejects_equal_score_report(self):
        with tempfile.TemporaryDirectory() as root:
            db = connect(Path(root) / 'jobs.db')
            try:
                ident = harness.propose(db, 1, {'instructions': 'Check edge cases'}, 'test')
                report = {'type':'harness-pilot-v1','complete':True,'candidate_id':ident,
                          'candidate_digest':harness.get(db, ident)['digest'],'cases':self.cases()}
                file = Path(root) / 'report.json'
                file.write_text(json.dumps(report))
                with self.assertRaises(ValueError):
                    adopt_report(db, ident, root, 'human', file)
                self.assertEqual(harness.active(db, root), 1)
            finally:
                db.close()

    def test_development_only_gain_does_not_justify_adoption(self):
        cases = self.cases()
        cases[0]['verdict'] = 'rejected'
        self.assertFalse(decide(cases)['eligible'])

    def test_qualified_report_binds_runtime_and_supports_rollback(self):
        with tempfile.TemporaryDirectory() as root:
            db = connect(Path(root) / 'jobs.db')
            try:
                ident = harness.propose(db, 1, {'instructions': 'Validate edge cases'}, 'test')
                cases = self.cases()
                cases[2]['verdict'] = 'rejected'  # Baseline held-out failure; candidate passes.
                report = {'type':'harness-pilot-v1','complete':True,'candidate_id':ident,
                          'candidate_digest':harness.get(db, ident)['digest'],
                          'engine_digest':'outdated-engine','cases':cases}
                file = Path(root) / 'report.json'
                file.write_text(json.dumps(report))
                with self.assertRaises(ValueError):
                    adopt_report(db, ident, root, 'human', file)
                report['engine_digest'] = harness.engine_digest()
                file.write_text(json.dumps(report))
                adopt_report(db, ident, root, 'human', file)
                self.assertEqual(harness.active(db, root), ident)
                harness.rollback(db, 1, root, 'human', 'Return to known baseline')
                self.assertEqual(harness.active(db, root), 1)
            finally:
                db.close()

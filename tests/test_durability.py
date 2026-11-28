import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from always_on_agent import durability, feedback, lifecycle, memory, workspaces
from always_on_agent.capture import HeadTail, Receipts
from always_on_agent.cli import claim, connect, enqueue, execute, finish, check_attempt


class DurableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / 'jobs.db'
        self.db = connect(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def command(self, **extra):
        payload = {'argv':[sys.executable,'-c',"from pathlib import Path; p=Path('effects'); p.write_text(p.read_text()+'x' if p.exists() else 'x')"],
                   'check':[sys.executable,'-c',"from pathlib import Path; assert Path('effects').read_text()=='x'"]}
        payload.update(extra)
        return enqueue(self.db,'command',payload,self.root,retries=0)

    def test_resume_verification_without_repeating_execution(self):
        ident = self.command()
        job = claim(self.db)
        output = execute(job, threading.Event(), self.db)
        finish(self.db, job, None, output, hold=True)
        durability.recover(self.db)
        resumed = claim(self.db)
        self.assertEqual(resumed['attempt_id'],job['attempt_id'])
        self.assertEqual(resumed['resume_phase'],'verify')
        lifecycle.process(self.db,resumed,threading.Event())
        self.assertEqual((self.root/'effects').read_text(),'x')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?',(ident,)).fetchone()[0],'succeeded')

    def test_completed_checker_is_not_repeated_after_crash(self):
        job_id = self.command(check=[sys.executable,'-c',"from pathlib import Path; p=Path('checks'); p.write_text(p.read_text()+'x' if p.exists() else 'x')"])
        job=claim(self.db)
        output=execute(job,threading.Event(),self.db)
        finish(self.db,job,None,output,hold=True)
        check_attempt(self.db,job,threading.Event())
        durability.recover(self.db)
        lifecycle.process(self.db,claim(self.db),threading.Event())
        self.assertEqual((self.root/'checks').read_text(),'x')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM verification_runs').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM evaluations').fetchone()[0],1)

    def test_unknown_effects_require_review_unless_explicitly_safe(self):
        ident=self.command()
        job=claim(self.db)
        durability.recover(self.db)
        self.assertEqual(self.db.execute('SELECT status FROM jobs WHERE id=?',(ident,)).fetchone()[0],'needs_review')
        self.assertIsNone(claim(self.db))
        durability.control(self.db,ident,'retry',acknowledge=True)
        resumed=claim(self.db)
        self.assertEqual(resumed['cycle_id'],job['cycle_id'])
        self.assertEqual(durability.operation_key(self.db,resumed),durability.operation_key(self.db,job))

    def test_submission_key_deduplicates_and_rejects_changed_request(self):
        payload={'argv':['true']}
        first=enqueue(self.db,'command',payload,self.root,key='request-1')
        self.assertEqual(enqueue(self.db,'command',payload,self.root,key='request-1'),first)
        with self.assertRaises(ValueError):
            enqueue(self.db,'command',{'argv':['false']},self.root,key='request-1')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)

    def test_pause_resume_cancel_and_unverified_completion(self):
        ident=enqueue(self.db,'command',{'argv':[sys.executable,'-c','pass']},self.root)
        durability.control(self.db,ident,'pause')
        self.assertIsNone(claim(self.db))
        durability.control(self.db,ident,'resume')
        lifecycle.process(self.db,claim(self.db),threading.Event())
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'completed_unverified')
        other=enqueue(self.db,'command',{'argv':['true']},self.root)
        durability.control(self.db,other,'cancel')
        self.assertIsNone(claim(self.db))
        with self.assertRaises(ValueError):
            durability.control(self.db,other,'resume')

    def test_explicit_checker_retry_does_not_repeat_effect(self):
        checker=self.root/'checker.py'
        checker.write_text('raise SystemExit(2)')
        ident=self.command(check=[sys.executable,str(checker)])
        lifecycle.process(self.db,claim(self.db),threading.Event())
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'needs_review')
        checker.write_text('raise SystemExit(0)')
        durability.control(self.db,ident,'retry',acknowledge=True)
        lifecycle.process(self.db,claim(self.db),threading.Event())
        self.assertEqual((self.root/'effects').read_text(),'x')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM verification_runs').fetchone()[0],2)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'succeeded')

    def test_workspace_keeps_source_unchanged_and_includes_new_files_in_patch(self):
        repo=self.root/'source';repo.mkdir()
        subprocess.run(['git','init','-q',str(repo)],check=True)
        (repo/'original.py').write_text('value=1\n')
        subprocess.run(['git','-C',str(repo),'add','.'],check=True)
        subprocess.run(['git','-C',str(repo),'-c','user.name=test','-c','user.email=test@localhost','commit','-qm','fixture'],check=True)
        binary=self.root/'bin';binary.mkdir()
        executable=binary/'codex'
        executable.write_text(f'#!{sys.executable}\nfrom pathlib import Path\nPath("new.py").write_text("value=2\\n")\n')
        executable.chmod(0o700)
        payload={'prompt':'Add new.py','check':[sys.executable,'-c',"from pathlib import Path; assert Path('new.py').read_text()=='value=2\\n'"]}
        enqueue(self.db,'codex',payload,repo,retries=0)
        job=claim(self.db)
        with patch.dict(os.environ,{'PATH':str(binary)+os.pathsep+os.environ['PATH']}):
            lifecycle.process(self.db,job,threading.Event())
        self.assertFalse((repo/'new.py').exists())
        self.assertEqual((repo/'original.py').read_text(),'value=1\n')
        artifact=self.db.execute('SELECT * FROM artifacts').fetchone()
        self.assertIn('new.py',Path(artifact['path']).read_text())
        row=self.db.execute('SELECT * FROM workspaces').fetchone()
        self.assertTrue(row['branch'].startswith('codex/'))
        removed=workspaces.release(self.db,job['cycle_id'])
        self.assertFalse(Path(row['path']).exists())
        self.assertTrue(Path(removed['archive']).exists())

    def test_memory_feedback_is_linked_to_retrieval_and_excludes_misleading_lesson(self):
        dep=self.root/'dependency';dep.write_text('one')
        ident=memory.add(self.db,self.root,'Retry requests safely','verified',dependencies=['dependency'],reuse='recurs')
        memory.change(self.db,ident,'approve','human')
        enqueue(self.db,'codex',{'isolate':False,'prompt':'retry requests'},self.root)
        job=claim(self.db)
        memory.context(self.db,job)
        feedback.record(self.db,job['attempt_id'],ident,'misleading','human','Advice caused a wrong retry')
        self.assertEqual(memory.retrieve(self.db,self.root,'retry'),[])
        self.assertEqual(feedback.report(self.db)[0]['feedback_coverage'],1)
        with self.assertRaises(ValueError):
            feedback.record(self.db,job['attempt_id'],ident+1,'helpful','human','not read')
        memory.revalidate(self.db,ident,'human','Rechecked the advice')
        memory.change(self.db,ident,'approve','human')
        self.assertTrue(memory.retrieve(self.db,self.root,'retry'))

    def test_crash_during_pause_does_not_bypass_effect_review(self):
        ident=self.command()
        claim(self.db)
        durability.control(self.db,ident,'pause')
        durability.recover(self.db)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'needs_review')
        with self.assertRaises(ValueError):durability.control(self.db,ident,'resume')
        with self.assertRaises(ValueError):durability.control(self.db,ident,'pause')

    def test_acknowledged_verification_can_accept_partial_artifacts_without_rerun(self):
        ident=self.command()
        job=claim(self.db)
        execute(job,threading.Event(),self.db)
        finish(self.db,job,'Interrupted after effect','',hold=True,outcome_status='interrupted')
        lifecycle.conclude(self.db,job,'interrupted')
        durability.control(self.db,ident,'verify',acknowledge=True)
        durability.recover(self.db)
        restored=claim(self.db)
        self.assertEqual(restored['resume_phase'],'verify')
        lifecycle.process(self.db,restored,threading.Event())
        self.assertEqual((self.root/'effects').read_text(),'x')
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'succeeded')

    def test_cancelled_review_cycle_can_release_resources(self):
        ident=self.command()
        job=claim(self.db)
        durability.recover(self.db)
        durability.control(self.db,ident,'cancel')
        self.assertEqual(self.db.execute('SELECT status FROM cycles').fetchone()[0],'cancelled')

    def test_metrics_do_not_mix_monitoring_and_command_outcomes(self):
        from always_on_agent.cli import metrics
        job_id=self.command()
        lifecycle.process(self.db,claim(self.db),threading.Event())
        enqueue(self.db,'http',{'url':'http://example.invalid'},self.root)
        job=claim(self.db)
        finish(self.db,job,'offline','')
        self.assertEqual(metrics(self.db,kind='command')['accepted_attempts'],1)
        self.assertEqual(metrics(self.db,kind='command')['completed_attempts'],1)
        self.assertEqual(metrics(self.db,kind='http')['completed_attempts'],1)
        self.assertEqual(metrics(self.db,kind='codex')['attempts'],0)



class CaptureTests(unittest.TestCase):
    def test_head_tail_keeps_end_without_unbounded_growth(self):
        log=HeadTail(10,20)
        log.feed(b'A'*10+b'X'*100+b'FINAL')
        stream=io.BytesIO();log.write(stream)
        self.assertTrue(stream.getvalue().startswith(b'A'*10))
        self.assertTrue(stream.getvalue().endswith(b'FINAL'))
        self.assertLessEqual(len(log.head)+log.tail_bytes,30)

    def test_usage_survives_diagnostic_truncation(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'receipts'
            recorder=Receipts(path)
            for _ in range(2000):
                recorder.feed(b'noise\n'*1000)
            recorder.feed(b'{"type":"turn.completed","usage":{"input_tokens":9,"output_tokens":2}}\n')
            recorder.close()
            events=[json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(events[0]['usage']['input_tokens'],9)
            self.assertTrue(events[-1]['complete'])
            self.assertLess(path.stat().st_size,1024*1024)


class LaneTests(unittest.TestCase):
    def test_actual_worker_kill_resumes_checker_without_repeating_command(self):
        workers=[]
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'jobs.db';db=connect(path)
            marker=Path(root)/'checking'
            effects=Path(root)/'effects'
            command=[sys.executable,'-c',f'from pathlib import Path; p=Path({str(effects)!r}); p.write_text(p.read_text()+"x" if p.exists() else "x")']
            checker=[sys.executable,'-c',f'from pathlib import Path; import time; p=Path({str(marker)!r}); first=not p.exists(); p.write_text("started"); time.sleep(60 if first else 0); assert Path({str(effects)!r}).read_text()=="x"']
            ident=enqueue(db,'command',{'argv':command,'check':checker,'check_timeout':70},root)
            invocation=[sys.executable,'-m','always_on_agent','--db',str(path),'run','--poll','.02']
            try:
                first=subprocess.Popen(invocation,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);workers.append(first)
                end=time.monotonic()+5
                while not marker.exists() and time.monotonic()<end:time.sleep(.02)
                self.assertTrue(marker.exists())
                first.kill();first.wait(timeout=5)
                second=subprocess.Popen(invocation,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);workers.append(second)
                end=time.monotonic()+5
                while time.monotonic()<end:
                    if db.execute('SELECT status FROM jobs WHERE id=?',(ident,)).fetchone()[0]=='succeeded':break
                    time.sleep(.02)
                else:self.fail('Verification did not resume after worker kill')
                self.assertEqual(effects.read_text(),'x')
                self.assertEqual(db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0],1)
            finally:
                for worker in workers:
                    if worker.poll() is None:worker.terminate()
                    worker.wait(timeout=10)
                db.close()

    def test_monitoring_progresses_while_general_worker_is_busy(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.end_headers()
            def log_message(self,*_):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        worker=None
        try:
            with tempfile.TemporaryDirectory() as root:
                path=Path(root)/'jobs.db';db=connect(path)
                marker=Path(root)/'busy'
                enqueue(db,'command',{'argv':[sys.executable,'-c',f'from pathlib import Path; import time; Path({str(marker)!r}).write_text("busy"); time.sleep(10)']},root,timeout=15)
                worker=subprocess.Popen([sys.executable,'-m','always_on_agent','--db',str(path),'run','--poll','.02'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                end=time.monotonic()+5
                while not marker.exists() and time.monotonic()<end:time.sleep(.02)
                self.assertTrue(marker.exists())
                ident=enqueue(db,'http',{'url':f'http://127.0.0.1:{server.server_port}/'},root,timeout=1)
                start=time.monotonic()
                while time.monotonic()-start<2:
                    if db.execute('SELECT 1 FROM outcomes o JOIN attempts a ON a.id=o.attempt_id WHERE a.job_id=?',(ident,)).fetchone():break
                    time.sleep(.02)
                else:self.fail('HTTP check was blocked by the command')
                self.assertEqual(db.execute('SELECT status FROM jobs WHERE id=1').fetchone()[0],'running')
                worker.terminate();worker.wait(timeout=10);worker=None
                db.close()
        finally:
            if worker:worker.terminate();worker.wait(timeout=10)
            server.shutdown();server.server_close()

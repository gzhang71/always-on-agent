"""Predeclared real-repository trials with isolated patches and explicit review."""
import hashlib
import json
from pathlib import Path
import sys


def load(path):
    path=Path(path).resolve()
    raw=path.read_bytes()
    manifest=json.loads(raw)
    tasks=manifest.get('tasks')
    if not isinstance(tasks,list) or not tasks or len(tasks)>50:
        raise ValueError('Trial manifest needs 1–50 tasks')
    ids=set()
    for task in tasks:
        if not isinstance(task.get('id'),str) or task['id'] in ids or not task.get('acceptance') or not task.get('prompt') or not isinstance(task.get('check'),list):
            raise ValueError('Each trial needs a unique id, prompt, acceptance, and check argv')
        ids.add(task['id'])
    repo=(path.parent/manifest.get('repo','..')).resolve()
    return manifest,repo,hashlib.sha256(raw).hexdigest()


def enqueue_trials(db,path,model=None):
    from .cli import enqueue
    manifest,repo,digest=load(path)
    output=[]
    for task in manifest['tasks']:
        payload={'prompt':task['prompt'],'check':[part.replace('{python}',sys.executable) for part in task['check']],
                 'check_timeout':60,'check_files':manifest.get('protected_tests',[]),'isolate':True,
                 'base_ref':manifest.get('base_ref','HEAD'),'sandbox':'workspace-write','model':model,
                 'repairs':1,'task_timeout':240,'max_tokens':400000,'retry_policy':'never'}
        ident=enqueue(db,'codex',payload,repo,timeout=120,retries=0,acceptance=task['acceptance'],key=f'trial:{digest}:{task["id"]}')
        output.append({'task':task['id'],'job':ident})
    return {'manifest':digest,'jobs':output,'policy':'Independent checks and reviewable worktree patches; acceptance is not human review.'}


def report_trials(db,path):
    from .cli import history
    manifest,repo,digest=load(path)
    output=[]
    for task in manifest['tasks']:
        row=db.execute('SELECT job_id FROM submissions WHERE key=?',(f'trial:{digest}:{task["id"]}',)).fetchone()
        if row is None:
            output.append({'task':task['id'],'state':'not_enqueued'});continue
        job=db.execute('SELECT * FROM jobs WHERE id=?',(row[0],)).fetchone()
        attempts=history(db,row[0])
        latest=attempts[-1] if attempts else None
        artifacts=[dict(r) for r in db.execute('''SELECT r.attempt_id,r.path,r.digest,r.bytes,r.created FROM artifact_revisions r JOIN attempts a ON a.id=r.attempt_id WHERE a.job_id=?
            UNION ALL SELECT r.attempt_id,r.path,r.digest,r.bytes,r.created FROM artifacts r JOIN attempts a ON a.id=r.attempt_id WHERE a.job_id=? AND NOT EXISTS(SELECT 1 FROM artifact_revisions n WHERE n.attempt_id=r.attempt_id) ORDER BY attempt_id,created''',(row[0],row[0]))]
        output.append({'task':task['id'],'job':row[0],'state':job['status'],'attempts':len(attempts),
                       'execution_status':latest['status'] if latest else None,
                       'predeclared_check_verdict':(db.execute('SELECT verdict FROM checks WHERE attempt_id=?',(latest['id'],)).fetchone() or [None])[0] if latest else None,
                       'verdict':latest['verdict'] if latest else None,'reviewer':latest['reviewer'] if latest else None,
                       'reported_review_minutes':latest['intervention_minutes'] if latest else None,'artifacts':artifacts})
    return {'manifest':digest,'tasks':output,
            'execution_successes':sum(t.get('execution_status')=='succeeded' for t in output),
            'predeclared_check_acceptances':sum(t.get('predeclared_check_verdict')=='accepted' for t in output),
            'accepted':sum(t.get('verdict')=='accepted' for t in output),
            'explicit_reviews':sum(t.get('reviewer') not in (None,'predeclared-check') for t in output),
            'limits':'Recorded checks and reviews; no inference of unreported human effort or general production effectiveness.'}

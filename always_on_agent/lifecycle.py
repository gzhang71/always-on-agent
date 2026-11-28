"""Bounded prepare/execute/verify/repair lifecycle and structured evidence."""
from pathlib import Path
import json
import time

from . import harness, memory, durability, workspaces


class ExecutionError(RuntimeError):
    def __init__(self, message, exit_code=None):
        super().__init__(message)
        self.exit_code = exit_code


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS cycles (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            started REAL NOT NULL, deadline REAL NOT NULL, repairs INTEGER NOT NULL DEFAULT 0,
            failures INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active', feedback TEXT);
        CREATE TABLE IF NOT EXISTS attempt_cycles (
            attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id), cycle_id INTEGER NOT NULL REFERENCES cycles(id));
        CREATE TABLE IF NOT EXISTS traces (
            id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
            created REAL NOT NULL, phase TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS traces_attempt ON traces(attempt_id,id);
        CREATE INDEX IF NOT EXISTS cycles_job ON cycles(job_id,status);
    ''')
    for table in ('attempt_cycles', 'traces'):
        for operation in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")

    if 'completed' not in {row[1] for row in db.execute('PRAGMA table_info(cycles)')}:
        try:
            db.execute('ALTER TABLE cycles ADD COLUMN completed REAL')
        except Exception:
            if 'completed' not in {row[1] for row in db.execute('PRAGMA table_info(cycles)')}:
                raise
    db.commit()


def trace(db, attempt_id, phase, kind, detail=None):
    encoded = memory.redact(json.dumps(detail or {}, sort_keys=True, default=str))
    if len(encoded) > 12000:
        encoded = json.dumps({'truncated': True, 'preview': encoded[:10000]})
    # This function participates in the caller's transaction.
    db.execute('INSERT INTO traces(attempt_id,created,phase,kind,detail) VALUES(?,?,?,?,?)',
               (attempt_id, time.time(), phase, kind, encoded))


def claimed(db, job):
    payload = json.loads(job['payload'])
    cycle = db.execute("SELECT * FROM cycles WHERE job_id=? AND status='active' ORDER BY id DESC LIMIT 1", (job['id'],)).fetchone()
    if cycle is None:
        # Persist a deadline once for the entire cycle, including queue backoff and repair.
        repairs = payload.get('repairs', 0)
        fresh = job['kind'] == 'codex' and payload.get('isolate') and payload.get('check')
        check_stages = 2 + len(payload.get('_contract', {}).get('smoke', [])) + len(payload.get('_contract', {}).get('regression', [])) if fresh else 1
        duration = payload.get('task_timeout') or (job['timeout'] * (job['max_attempts'] + repairs) + payload.get('check_timeout', 60) * (1 + repairs) * check_stages)
        now = time.time()
        ident = db.execute('INSERT INTO cycles(job_id,started,deadline) VALUES(?,?,?)', (job['id'], now, now + duration)).lastrowid
        cycle = db.execute('SELECT * FROM cycles WHERE id=?', (ident,)).fetchone()
    job['cycle_id'] = cycle['id']
    job['deadline'] = cycle['deadline']
    if cycle['feedback']:
        payload['_feedback'] = cycle['feedback']
    payload.setdefault('harness_id', harness.active(db, job['cwd']))
    job['payload'] = json.dumps(payload)
    db.execute('INSERT INTO attempt_cycles VALUES(?,?)', (job['attempt_id'], cycle['id']))
    trace(db, job['attempt_id'], 'prepare', 'claimed',
          {'cycle_id': cycle['id'], 'deadline': cycle['deadline'], 'harness_id': payload['harness_id']})


def token_usage(db, cycle_id):
    row = db.execute('''SELECT COALESCE(SUM(u.input_tokens),0)+COALESCE(SUM(u.output_tokens),0)
        FROM usage u JOIN attempt_cycles ac ON ac.attempt_id=u.attempt_id WHERE ac.cycle_id=?''', (cycle_id,)).fetchone()
    return row[0]


def budget_reason(db, job):
    if time.time() >= job['deadline']:
        return 'wall_time'
    maximum = json.loads(job['payload']).get('max_tokens')
    if maximum is not None:
        incomplete = db.execute('SELECT 1 FROM usage_integrity u JOIN attempt_cycles ac ON ac.attempt_id=u.attempt_id WHERE ac.cycle_id=? AND u.complete=0 LIMIT 1', (job['cycle_id'],)).fetchone()
        if incomplete:
            return 'usage_unavailable'
        missing = db.execute('''SELECT 1 FROM attempt_cycles ac
            JOIN outcomes o ON o.attempt_id=ac.attempt_id JOIN attempt_specs s ON s.attempt_id=ac.attempt_id
            WHERE ac.cycle_id=? AND json_extract(s.spec,'$.kind')='codex'
            AND NOT EXISTS(SELECT 1 FROM usage u WHERE u.attempt_id=ac.attempt_id AND u.input_tokens IS NOT NULL AND u.output_tokens IS NOT NULL) LIMIT 1''', (job['cycle_id'],)).fetchone()
        if missing:
            return 'usage_unavailable'
    if maximum is not None and token_usage(db, job['cycle_id']) >= maximum:
        return 'reported_tokens'
    return None


def classify(exc):
    if isinstance(exc, InterruptedError):
        return 'interrupted'
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, (OSError,)) or getattr(exc, 'exit_code', None) in (126, 127):
        return 'infrastructure'
    return 'execution_failure'


def conclude(db, job, category, feedback='', accepted=False):
    payload = json.loads(job['payload'])
    with db:
        cycle = db.execute('SELECT * FROM cycles WHERE id=?', (job['cycle_id'],)).fetchone()
        reason = budget_reason(db, job)
        next_due = time.time()
        pending = False
        policy = payload.get('retry_policy', 'never')
        if category == 'interrupted':
            pending = policy == 'safe' and not reason
        elif not reason and category == 'task_result' and job['kind'] == 'codex' and cycle['repairs'] < payload.get('repairs', 0):
            pending = True
            db.execute('UPDATE cycles SET repairs=repairs+1,feedback=? WHERE id=?',
                       (memory.redact(feedback[-3000:]), cycle['id']))
            trace(db, job['attempt_id'], 'repair', 'scheduled', {'source_attempt': job['attempt_id'], 'repair_number': cycle['repairs'] + 1})
        elif not reason and policy == 'safe' and category in ('provider_wait', 'infrastructure', 'timeout', 'execution_failure') and cycle['failures'] < job['max_attempts'] - 1:
            pending = True
            next_due += min(300, 2 ** min(cycle['failures'] + 1, 8))
            db.execute('UPDATE cycles SET failures=failures+1,feedback=? WHERE id=?',
                       (memory.redact(feedback[-3000:]), cycle['id']))
            trace(db, job['attempt_id'], 'retry', 'scheduled', {'category': category, 'due': next_due})
        request = durability.action(db, job['id'])
        uncertain = category in ('interrupted', 'timeout') and policy != 'safe'
        review = category in ('provider_wait', 'provider_blocked', 'unreviewed', 'checker_failure', 'verification_interrupted', 'artifact_failure') or uncertain
        if pending and category != 'interrupted':
            durability.checkpoint(db, job, 'execute')
        if request == 'cancel':
            status, pending = 'cancelled', False
        elif request == 'pause' and not uncertain:
            status, pending = 'paused', False
        elif pending:
            status = 'pending'
        elif review:
            status = 'needs_review'
        elif accepted:
            status = 'succeeded' if category == 'accepted' else 'completed_unverified'
        else:
            status = 'failed'
        attempts = job['attempts']
        terminal = status not in ('pending', 'paused', 'needs_review')
        if terminal:
            db.execute('UPDATE cycles SET status=?,completed=? WHERE id=?', (category if status != 'cancelled' else 'cancelled', time.time(), cycle['id']))
            durability.checkpoint(db, job, 'done')
            if job['interval'] is not None and status != 'cancelled':
                status, attempts, next_due = 'pending', 0, time.time() + job['interval']
        if status != 'pending' or terminal:
            trace(db, job['attempt_id'], 'finish', 'completed',
                  {'category': category, 'verified': accepted and category == 'accepted', 'budget_limit': reason, 'state': status})
        from .evaluation import transition
        transition(db, job, None if accepted else (feedback or category))
        if accepted:
            db.execute('UPDATE jobs SET last_error=NULL WHERE id=?', (job['id'],))
        if not accepted:
            db.execute('UPDATE jobs SET last_error=? WHERE id=?', (memory.redact((feedback or category)[-16000:]), job['id']))
        db.execute('UPDATE jobs SET status=?,due=?,attempts=?,updated=? WHERE id=?',
                   (status, next_due, attempts, time.time(), job['id']))
    if job.get('_venv') and (terminal or (status == 'pending' and category in ('task_result', 'provider_wait', 'infrastructure', 'execution_failure'))):
        import shutil
        shutil.rmtree(job['_venv'], ignore_errors=True)
    if status not in ('pending', 'paused'):
        try:
            from .review import bundle
            database = Path(db.execute('PRAGMA database_list').fetchone()[2])
            destination = database.parent / 'reviews' / f'attempt-{job["attempt_id"]}-{time.time_ns()}'
            result = bundle(db, job['id'], destination)
            with db:
                trace(db, job['attempt_id'], 'review', 'bundle', result)
        except Exception as exc:
            with db:
                trace(db, job['attempt_id'], 'review', 'export_failed', {'error': str(exc)})


def process(db, job, stop, heartbeat=None):
    from .cli import execute, finish, check_attempt
    payload = json.loads(job['payload'])
    budget = budget_reason(db, job)
    resumed = job.get('resume_phase') in ('verify', 'finalize')
    if budget and (not resumed or budget == 'wall_time'):
        if not resumed:
            finish(db, job, f'Task budget exhausted: {budget}', '', hold=True)
        conclude(db, job, 'unreviewed' if resumed else 'budget_exhausted', budget)
        return
    if not resumed:
        try:
            job = workspaces.prepare(db, job)
            if job['kind'] == 'codex' and payload.get('isolate'):
                from . import contracts
                root = Path(job['cwd'])
                for _ in Path(payload['_relative_cwd']).parts:
                    root = root.parent
                environment, python, venv = contracts.setup(db, job, root, stop, heartbeat)
                job['_environment'] = environment
                job['_python'] = python
                job['_venv'] = str(venv) if venv else None
        except Exception as exc:
            finish(db, job, str(exc), '', hold=True)
            conclude(db, job, 'infrastructure', str(exc))
            return
        execution_job = dict(job, timeout=min(job['timeout'], max(.01, job['deadline'] - time.time())))
        with db:
            version = harness.get(db, payload.get('harness_id'))
            trace(db, job['attempt_id'], 'prepare', 'harness', {'id': version['id'], 'digest': version['digest'], 'config': version['config']})
            trace(db, job['attempt_id'], 'execute', 'started', {'timeout': execution_job['timeout'], 'kind': job['kind'], 'cwd': job['cwd']})
            durability.checkpoint(db, job, 'execute')
        try:
            output = execute(execution_job, stop, db, heartbeat)
        except Exception as exc:
            category = classify(exc)
            if job['kind'] == 'codex':
                from . import providers
                signal = providers.classify(str(exc))
                if signal:
                    providers.record(db, payload, signal, memory.redact(str(exc)))
                    category = 'provider_wait' if signal in ('throttle', 'outage') and payload.get('retry_policy') == 'safe' else 'provider_blocked'
            finish(db, job, str(exc)[-16000:], '', hold=True, outcome_status='interrupted' if category == 'interrupted' else None)
            with db:
                trace(db, job['attempt_id'], 'execute', 'failed', {'category': category, 'error': str(exc)[-3000:]})
            try:
                workspaces.capture(db, job)
            except Exception as artifact_error:
                with db:
                    trace(db, job['attempt_id'], 'artifact', 'failed', {'error': str(artifact_error)})
            conclude(db, job, category, str(exc))
            return
        if job['kind'] == 'codex':
            from . import providers
            providers.succeeded(db, payload)
        finish(db, job, None, output, hold=True)
        with db:
            trace(db, job['attempt_id'], 'execute', 'succeeded')
    try:
        workspaces.capture(db, job)
    except Exception as exc:
        conclude(db, job, 'artifact_failure', str(exc))
        return
    if stop.is_set():
        request = durability.action(db, job['id'])
        if request:
            conclude(db, job, 'unreviewed')
        else:
            # Leave a persisted verification/finalization stage for the next worker.
            with db:
                db.execute("UPDATE jobs SET status='pending',due=?,updated=? WHERE id=?", (time.time(), time.time(), job['id']))
        return
    if payload.get('check'):
        if time.time() >= job['deadline']:
            conclude(db, job, 'unreviewed', 'Wall-time budget exhausted before verification')
            return
        check_job = dict(job)
        check_payload = dict(payload, check_timeout=min(payload.get('check_timeout', 60), max(.01, job['deadline'] - time.time())))
        check_job['payload'] = json.dumps(check_payload)
        result = check_attempt(db, check_job, stop, heartbeat=heartbeat)
        if result is None:
            conclude(db, job, 'unreviewed')
        else:
            if result['verdict'] == 'accepted' and job['kind'] == 'codex' and payload.get('isolate'):
                from .verification import verify
                result = verify(db, job, stop, heartbeat)
            conclude(db, job, result['category'], result['output'], accepted=result['verdict'] == 'accepted')
    else:
        conclude(db, job, 'execution_complete', accepted=True)

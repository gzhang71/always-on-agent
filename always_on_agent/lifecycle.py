"""Bounded prepare/execute/verify/repair lifecycle and structured evidence."""
import json
import time

from . import harness, memory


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
        duration = payload.get('task_timeout') or (job['timeout'] * (job['max_attempts'] + repairs) + payload.get('check_timeout', 60) * (1 + repairs))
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
        if category == 'interrupted':
            pending = True
        elif not reason and category == 'task_result' and job['kind'] == 'codex' and cycle['repairs'] < payload.get('repairs', 0):
            pending = True
            db.execute('UPDATE cycles SET repairs=repairs+1,feedback=? WHERE id=?',
                       (memory.redact(feedback[-3000:]), cycle['id']))
            trace(db, job['attempt_id'], 'repair', 'scheduled', {'source_attempt': job['attempt_id'], 'repair_number': cycle['repairs'] + 1})
        elif not reason and category in ('infrastructure', 'timeout', 'execution_failure') and cycle['failures'] < job['max_attempts'] - 1:
            pending = True
            next_due += min(300, 2 ** min(cycle['failures'] + 1, 8))
            db.execute('UPDATE cycles SET failures=failures+1,feedback=? WHERE id=?',
                       (memory.redact(feedback[-3000:]), cycle['id']))
            trace(db, job['attempt_id'], 'retry', 'scheduled', {'category': category, 'due': next_due})
        if pending:
            status, attempts = 'pending', job['attempts']
        else:
            db.execute('UPDATE cycles SET status=?,completed=? WHERE id=?', (category, time.time(), cycle['id']))
            if job['interval'] is not None:
                status, attempts, next_due = 'pending', 0, time.time() + job['interval']
            else:
                status, attempts = ('succeeded' if accepted else 'failed'), job['attempts']
            trace(db, job['attempt_id'], 'finish', 'completed',
                  {'category': category, 'verified': accepted and category == 'accepted', 'budget_limit': reason})
        from .evaluation import transition
        transition(db, job, None if accepted else (feedback or category))
        if not accepted:
            db.execute('UPDATE jobs SET last_error=? WHERE id=?', (memory.redact((feedback or category)[-16000:]), job['id']))
        db.execute('UPDATE jobs SET status=?,due=?,attempts=?,updated=? WHERE id=?',
                   (status, next_due, attempts, time.time(), job['id']))


def process(db, job, stop, heartbeat=None):
    from .cli import execute, finish, check_attempt
    payload = json.loads(job['payload'])
    budget = budget_reason(db, job)
    if budget:
        finish(db, job, f'Task budget exhausted: {budget}', '', hold=True)
        conclude(db, job, 'budget_exhausted', budget)
        return
    execution_job = dict(job, timeout=min(job['timeout'], max(.01, job['deadline'] - time.time())))
    with db:
        version = harness.get(db, payload.get('harness_id'))
        trace(db, job['attempt_id'], 'prepare', 'harness', {'id': version['id'], 'digest': version['digest'], 'config': version['config']})
        trace(db, job['attempt_id'], 'execute', 'started', {'timeout': execution_job['timeout'], 'kind': job['kind']})
    try:
        output = execute(execution_job, stop, db, heartbeat)
    except Exception as exc:
        category = classify(exc)
        finish(db, job, str(exc)[-16000:], '', hold=True, outcome_status='interrupted' if category == 'interrupted' else None)
        with db:
            trace(db, job['attempt_id'], 'execute', 'failed', {'category': category, 'error': str(exc)[-3000:]})
        conclude(db, job, category, str(exc))
        return
    finish(db, job, None, output, hold=True)
    with db:
        trace(db, job['attempt_id'], 'execute', 'succeeded')
    if stop.is_set():
        # Preserve a completed side effect; do not blindly rerun it just to check it.
        conclude(db, job, 'unreviewed' if payload.get('check') else 'execution_complete', accepted=not payload.get('check'))
        return
    if payload.get('check'):
        if budget_reason(db, job):
            conclude(db, job, 'budget_exhausted')
            return
        check_job = dict(job)
        check_payload = dict(payload, check_timeout=min(payload.get('check_timeout', 60), max(.01, job['deadline'] - time.time())))
        check_job['payload'] = json.dumps(check_payload)
        result = check_attempt(db, check_job, stop, heartbeat=heartbeat)
        if result is None:
            conclude(db, job, 'unreviewed')
        else:
            conclude(db, job, result['category'], result['output'], accepted=result['verdict'] == 'accepted')
    else:
        # Execution-only work is not silently awarded an acceptance evaluation.
        conclude(db, job, 'execution_complete', accepted=True)

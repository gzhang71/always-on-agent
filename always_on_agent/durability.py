"""Submission identity, durable stage checkpoints, and operator job controls."""
import hashlib
import json
import os
import time
import uuid


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS agent_identity (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS submissions (key TEXT PRIMARY KEY, digest TEXT NOT NULL, job_id INTEGER NOT NULL REFERENCES jobs(id));
        CREATE TABLE IF NOT EXISTS checkpoints (
            cycle_id INTEGER PRIMARY KEY REFERENCES cycles(id), attempt_id INTEGER NOT NULL REFERENCES attempts(id),
            phase TEXT NOT NULL, job TEXT NOT NULL, updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS verification_runs (
            key TEXT PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
            argv TEXT NOT NULL, started REAL NOT NULL, finished REAL NOT NULL,
            verdict TEXT NOT NULL, category TEXT NOT NULL, output TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_controls (job_id INTEGER PRIMARY KEY REFERENCES jobs(id), action TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS control_events (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), created REAL NOT NULL, action TEXT NOT NULL);
    ''')
    for table in ('agent_identity','submissions','verification_runs','control_events'):
        for op in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")
    with db:
        db.execute('INSERT OR IGNORE INTO agent_identity VALUES(1,?)', (uuid.uuid4().hex,))


def fingerprint(kind, payload, cwd, delay, interval, timeout, retries, acceptance):
    return hashlib.sha256(json.dumps([kind, payload, cwd, delay, interval, timeout, retries, acceptance], sort_keys=True).encode()).hexdigest()


def duplicate(db, key, digest):
    if key is None:
        return None
    if not key.strip() or len(key) > 200:
        raise ValueError('Submission key must contain 1–200 characters')
    row = db.execute('SELECT * FROM submissions WHERE key=?', (key,)).fetchone()
    if row:
        if row['digest'] != digest:
            raise ValueError('Submission key already identifies a different request')
        return row['job_id']
    return None


def operation_key(db, job):
    ident = db.execute('SELECT value FROM agent_identity WHERE id=1').fetchone()[0]
    return f'{ident}:{job["id"]}:{job["cycle_id"]}'


def checkpoint(db, job, phase):
    saved = {key: value for key, value in job.items() if key != 'resume_phase'}
    db.execute('''INSERT INTO checkpoints VALUES(?,?,?,?,?) ON CONFLICT(cycle_id)
        DO UPDATE SET attempt_id=excluded.attempt_id,phase=excluded.phase,job=excluded.job,updated=excluded.updated''',
               (job['cycle_id'], job['attempt_id'], phase, json.dumps(saved), time.time()))


def recover(db):
    from . import lifecycle
    # Called while holding the worker lock; each recovery decision is transactional.
    with db:
        rows = db.execute("SELECT * FROM jobs WHERE status='running'").fetchall()
        for row in rows:
            attempt = db.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1', (row['id'],)).fetchone()
            if not attempt:
                db.execute("UPDATE jobs SET status='needs_review' WHERE id=?", (row['id'],))
                continue
            outcome = db.execute('SELECT * FROM outcomes WHERE attempt_id=?', (attempt['id'],)).fetchone()
            stage = db.execute('SELECT cp.* FROM checkpoints cp WHERE cp.attempt_id=?', (attempt['id'],)).fetchone()
            lifecycle.trace(db, attempt['id'], 'recover', 'checkpoint', {'phase': stage['phase'] if stage else 'unknown'})
            if stage and outcome and (stage['phase'] == 'verify' or stage['phase'] == 'finalize' and outcome['status'] == 'succeeded'):
                # The existing attempt is resumed: no new execution, receipt, or outcome.
                status = 'pending'
            elif stage and stage['phase'] == 'done':
                status = 'needs_review'
            else:
                if not outcome:
                    db.execute('INSERT INTO outcomes VALUES(?,?,?,?,?)',
                               (attempt['id'], time.time(), 'interrupted', 'Worker stopped before execution completion was recorded', ''))
                policy = json.loads(row['payload']).get('retry_policy', 'never')
                status = 'pending' if policy == 'safe' else 'needs_review'
                db.execute("UPDATE cycles SET feedback=? WHERE id=(SELECT cycle_id FROM attempt_cycles WHERE attempt_id=?) AND status='active'",
                           (f'Worker interrupted attempt {attempt["id"]}; inspect existing effects before continuing.', attempt['id']))
            control = action(db, row['id'])
            if control == 'cancel':
                status = 'cancelled'
            elif control == 'pause' and status != 'needs_review':
                status = 'paused'
            if status == 'cancelled':
                db.execute("UPDATE checkpoints SET phase='done',updated=? WHERE cycle_id IN (SELECT id FROM cycles WHERE job_id=? AND status='active')", (time.time(),row['id']))
                db.execute("UPDATE cycles SET status='cancelled',completed=? WHERE job_id=? AND status='active'", (time.time(),row['id']))
            db.execute('UPDATE jobs SET status=?,updated=? WHERE id=?', (status, time.time(), row['id']))


def action(db, job_id):
    row = db.execute('SELECT action FROM job_controls WHERE job_id=?', (job_id,)).fetchone()
    return row[0] if row else None


class Stop:
    def __init__(self, event, db, job_id):
        self.event, self.db, self.job_id = event, db, job_id

    def is_set(self):
        return self.event.is_set() or action(self.db, self.job_id) in ('pause', 'cancel')

    def wait(self, seconds):
        self.event.wait(seconds)
        return self.is_set()


def control(db, job_id, request, acknowledge=False):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise ValueError('Job does not exist')
        if request in ('retry','verify'):
            if row['status'] != 'needs_review' or not acknowledge:
                raise ValueError('Retry requires needs_review state and --acknowledge-effects')
            cp = db.execute("SELECT cp.* FROM checkpoints cp JOIN cycles c ON c.id=cp.cycle_id WHERE c.job_id=? AND c.status='active' ORDER BY c.id DESC LIMIT 1", (job_id,)).fetchone()
            if cp:
                saved = json.loads(cp['job'])
                if saved['deadline'] <= time.time():
                    raise ValueError('Original task deadline expired; enqueue an explicitly reviewed new request')
                if request == 'verify':
                    if not json.loads(saved['payload']).get('check'):
                        raise ValueError('Verification requires a predeclared checker')
                    saved['_verification_key'] = uuid.uuid4().hex
                    checkpoint(db,saved,'verify')
                elif cp['phase'] == 'verify':
                    saved['_verification_key'] = uuid.uuid4().hex
                    checkpoint(db, saved, 'verify')
            elif request == 'verify':
                raise ValueError('No recoverable execution checkpoint to verify')
            db.execute('DELETE FROM job_controls WHERE job_id=?', (job_id,))
            db.execute("UPDATE jobs SET status='pending',due=?,updated=? WHERE id=?", (time.time(), time.time(), job_id))
        elif request == 'resume':
            if row['status'] != 'paused':
                raise ValueError('Only paused jobs can resume; deadlines are not reset')
            db.execute('DELETE FROM job_controls WHERE job_id=?', (job_id,))
            db.execute("UPDATE jobs SET status='pending',due=?,updated=? WHERE id=?", (time.time(), time.time(), job_id))
        elif request in ('pause', 'cancel'):
            if request == 'pause' and row['status'] == 'needs_review':
                raise ValueError('Review-required work needs an acknowledged retry, not pause/resume')
            if row['status'] not in ('pending', 'running', 'paused', 'needs_review'):
                raise ValueError('Job is already terminal')
            db.execute('INSERT INTO job_controls VALUES(?,?) ON CONFLICT(job_id) DO UPDATE SET action=excluded.action', (job_id, request))
            if row['status'] != 'running':
                db.execute('UPDATE jobs SET status=?,updated=? WHERE id=?', ('paused' if request == 'pause' else 'cancelled', time.time(), job_id))
        else:
            raise ValueError('Unknown control action')
        if request == 'cancel' and row['status'] != 'running':
            db.execute("UPDATE checkpoints SET phase='done',updated=? WHERE cycle_id IN (SELECT id FROM cycles WHERE job_id=? AND status='active')", (time.time(),job_id))
            db.execute("UPDATE cycles SET status='cancelled',completed=? WHERE job_id=? AND status='active'", (time.time(),job_id))
        db.execute('INSERT INTO control_events(job_id,created,action) VALUES(?,?,?)', (job_id, time.time(), request))
    return {'job': job_id, 'requested': request}

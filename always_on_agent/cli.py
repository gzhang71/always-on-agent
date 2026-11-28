from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from . import memory, evaluation, harness, lifecycle, durability, workspaces, feedback, providers, contracts

LOG = logging.getLogger("agent")


def connect(path):
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
        cwd TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        due REAL NOT NULL, interval REAL, timeout REAL NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
        last_error TEXT, last_output TEXT, updated REAL NOT NULL)""")
    # Additive migration preserves databases created by the initial worker.
    if 'acceptance' not in {row[1] for row in db.execute('PRAGMA table_info(jobs)')}:
        try:
            db.execute("ALTER TABLE jobs ADD COLUMN acceptance TEXT")
        except sqlite3.OperationalError:
            if 'acceptance' not in {row[1] for row in db.execute('PRAGMA table_info(jobs)')}:
                raise
    db.executescript("""
        CREATE INDEX IF NOT EXISTS jobs_due_claim ON jobs(status,due,id);
        CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            started REAL NOT NULL, acceptance TEXT);
        CREATE INDEX IF NOT EXISTS attempts_job_latest ON attempts(job_id,id);
        CREATE TABLE IF NOT EXISTS outcomes (
            attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id),
            finished REAL NOT NULL, status TEXT NOT NULL,
            error TEXT, output TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS evaluations (
            id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
            created REAL NOT NULL, verdict TEXT NOT NULL, reviewer TEXT NOT NULL,
            evidence TEXT NOT NULL, notes TEXT NOT NULL,
            intervention_minutes REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluations_attempt_latest ON evaluations(attempt_id,id);
    """)
    for table in ('attempts', 'outcomes', 'evaluations'):
        for operation in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")
    db.commit()
    memory.schema(db)
    evaluation.schema(db)
    harness.schema(db)
    lifecycle.schema(db)
    durability.schema(db)
    workspaces.schema(db)
    feedback.schema(db)
    providers.schema(db)
    db.execute('PRAGMA foreign_keys=ON')
    path.chmod(0o600)
    return db


def enqueue(db, kind, payload, cwd, delay=0, interval=None, timeout=300, retries=2, acceptance=None, key=None):
    def finite_number(value, *, positive):
        try:
            return isinstance(value,(int,float)) and not isinstance(value, bool) and math.isfinite(value) and (value > 0 if positive else value >= 0)
        except (TypeError, ValueError, OverflowError):
            return False

    if not finite_number(timeout, positive=True):
        raise ValueError('timeout must be finite and positive')
    if not finite_number(delay, positive=False):
        raise ValueError('delay must be finite and nonnegative')
    if interval is not None and not finite_number(interval, positive=True):
        raise ValueError('interval must be None or finite and positive')
    if type(retries) is not int or retries < 0:
        raise ValueError('retries must be a nonnegative integer')

    now = time.time()
    payload = json.loads(json.dumps(payload))
    scope = str(Path(cwd).resolve())
    digest = durability.fingerprint(kind, payload, scope, delay, interval, timeout, retries, acceptance)
    existing = durability.duplicate(db, key, digest)
    if existing is not None:
        return existing
    timeout,delay=float(timeout),float(delay)
    interval=float(interval) if interval is not None else None
    payload.setdefault('retry_policy', 'safe' if kind == 'http' else 'never')
    if payload['retry_policy'] not in ('safe', 'never'):
        raise ValueError('Retry policy must be safe or never')
    if kind == 'codex':
        payload.setdefault('isolate', True)
        if payload['isolate']:
            workspaces.pin(payload, scope)
            contracts.pin(payload)
    if not isinstance(payload.get('provider_key', 'codex:default'), str):
        raise ValueError('provider_key must be a string')
    payload.setdefault('harness_id', harness.active(db, scope))
    harness.get(db, payload['harness_id'])
    for field in ('task_timeout',):
        if payload.get(field) is not None and not 0 < payload[field] < float('inf'):
            raise ValueError(f'{field} must be finite and positive')
    for field in ('repairs', 'max_tokens'):
        value = payload.get(field)
        if value is not None and (type(value) is not int or value < (1 if field == 'max_tokens' else 0)):
            raise ValueError(f'Invalid {field}')
    reject_code = payload.get('check_reject_code', 1)
    if type(reject_code) is not int or not 1 <= reject_code <= 255:
        raise ValueError('Checker rejection code must be an integer from 1 to 255')
    if payload.get('repairs', 0) and (kind != 'codex' or not payload.get('check')):
        raise ValueError('Repair requires a coding task and a predeclared check')
    if payload.get('check_files') and not payload.get('isolate'):
        payload['check_fingerprints'] = memory.file_fingerprints(scope, payload['check_files'])
    if 'check' in payload and (not isinstance(payload['check'], list) or not payload['check'] or not all(isinstance(x, str) for x in payload['check'])):
        raise ValueError('Check must be a nonempty JSON array of command arguments')
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = durability.duplicate(db, key, digest)
        if existing is not None:
            return existing
        cursor = db.execute(
            "INSERT INTO jobs(kind,payload,cwd,due,interval,timeout,max_attempts,updated,acceptance) VALUES(?,?,?,?,?,?,?,?,?)",
            (kind, json.dumps(payload), str(Path(cwd).resolve()), now + delay,
             interval, timeout, retries + 1, now, acceptance),
        )
        if key is not None:
            db.execute('INSERT INTO submissions VALUES(?,?,?)', (key, digest, cursor.lastrowid))
    return cursor.lastrowid


def claim(db, lane="all"):
    # Serialize selection and transition even if another writer enqueues work.
    with db:
        db.execute("BEGIN IMMEDIATE")
        candidates = db.execute("SELECT * FROM jobs WHERE status='pending' AND due<=? AND (?='all' OR (?='monitor' AND kind='http') OR (?='work' AND kind!='http')) ORDER BY due,id", (time.time(), lane, lane, lane))
        job = None
        for candidate in candidates:
            resumable = db.execute("SELECT 1 FROM checkpoints cp JOIN cycles c ON c.id=cp.cycle_id WHERE c.job_id=? AND c.status='active' AND cp.phase IN ('verify','finalize')", (candidate['id'],)).fetchone()
            if candidate['kind'] != 'codex' or resumable or not providers.blocked(db, json.loads(candidate['payload'])):
                job = candidate
                break
        if job:
            saved = db.execute("SELECT cp.* FROM checkpoints cp JOIN cycles c ON c.id=cp.cycle_id WHERE c.job_id=? AND c.status='active' AND cp.phase IN ('verify','finalize') ORDER BY cp.cycle_id DESC LIMIT 1", (job['id'],)).fetchone()
            if saved:
                restored = json.loads(saved['job'])
                restored['resume_phase'] = saved['phase']
                db.execute("UPDATE jobs SET status='running',updated=? WHERE id=?", (time.time(), job['id']))
                lifecycle.trace(db, restored['attempt_id'], 'recover', 'resumed', {'phase': saved['phase']})
                return restored
            db.execute("UPDATE jobs SET status='running', attempts=attempts+1, updated=? WHERE id=?", (time.time(), job['id']))
            job = dict(job)
            job['attempts'] += 1
            db.execute('UPDATE attempt_sequence SET value=value+1 WHERE singleton=1')
            attempt_id = db.execute('SELECT value FROM attempt_sequence WHERE singleton=1').fetchone()[0]
            db.execute('INSERT INTO attempts(id,job_id,started,acceptance) VALUES(?,?,?,?)',
                       (attempt_id, job['id'], time.time(), job['acceptance']))
            job['attempt_id'] = attempt_id
            lifecycle.claimed(db, job)
            db.execute('INSERT INTO attempt_specs VALUES(?,?)',
                       (job['attempt_id'], json.dumps({key: job[key] for key in ('kind', 'payload', 'cwd', 'timeout', 'due')})))
        return job


def finish(db, job, error, output, hold=False, outcome_status=None):
    now = time.time()
    error = memory.redact(error) if error else None
    output = memory.redact(output)
    attempts = job['attempts']
    if error and attempts < job['max_attempts']:
        status, due = 'pending', now + min(300, 2 ** min(attempts, 8))
    elif job['interval'] is not None:
        status, due, attempts = 'pending', now + job['interval'], 0
    else:
        status, due = ('failed' if error else 'succeeded'), now
    with db:
        if not hold:
            evaluation.transition(db, job, error)
            if job.get('cycle_id') and (status != 'pending' or job['interval'] is not None and attempts == 0):
                db.execute('UPDATE cycles SET status=?,completed=? WHERE id=?', ('failed' if error else 'execution_complete', time.time(), job['cycle_id']))
        else:
            status, attempts = 'running', job['attempts']
        db.execute('INSERT INTO outcomes(attempt_id,finished,status,error,output) VALUES(?,?,?,?,?)',
                   (job['attempt_id'], now, outcome_status or ('failed' if error else 'succeeded'), error, output[-16000:]))
        if hold:
            durability.checkpoint(db, job, 'execute' if error else ('verify' if json.loads(job['payload']).get('check') else 'finalize'))
        db.execute("UPDATE jobs SET status=?,due=?,attempts=?,last_error=?,last_output=?,updated=? WHERE id=?",
                   (status, due, attempts, error, output[-16000:], now, job['id']))


def history(db, job_id=None, kind=None):
    return [dict(row) for row in db.execute("""
        SELECT a.*, j.kind AS job_kind, o.finished, o.status, o.error, o.output,
            e.id AS evaluation_id, e.verdict, e.reviewer, e.evidence, e.notes,
            e.intervention_minutes
        FROM attempts a JOIN jobs j ON j.id=a.job_id LEFT JOIN outcomes o ON o.attempt_id=a.id
        LEFT JOIN evaluations e ON e.id=(SELECT MAX(id) FROM evaluations WHERE attempt_id=a.id)
        WHERE (? IS NULL OR a.job_id=?) AND (? IS NULL OR j.kind=?) ORDER BY a.id
    """, (job_id, job_id, kind, kind))]


def evaluate(db, attempt_id, verdict, reviewer, evidence, notes='', intervention_minutes=0):
    if verdict not in ('accepted', 'rejected', 'inconclusive'):
        raise ValueError('Invalid verdict')
    if not reviewer.strip() or not evidence.strip():
        raise ValueError('Reviewer and evidence are required')
    if not 0 <= intervention_minutes < float('inf'):
        raise ValueError('Intervention minutes must be finite and nonnegative')
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT status FROM outcomes WHERE attempt_id=?', (attempt_id,)).fetchone()
        if row is None:
            raise ValueError('Attempt does not exist or has no recorded outcome')
        cursor = db.execute("""INSERT INTO evaluations
            (attempt_id,created,verdict,reviewer,evidence,notes,intervention_minutes)
            VALUES(?,?,?,?,?,?,?)""",
            (attempt_id, time.time(), verdict, reviewer, memory.redact(evidence), memory.redact(notes), intervention_minutes))
    return cursor.lastrowid


def metrics(db, kind=None):
    rows = history(db, kind=kind)
    completed = [row for row in rows if row['finished'] is not None]
    reviewed = [row for row in completed if row['verdict'] is not None]
    decisive = [row for row in reviewed if row['verdict'] != 'inconclusive']
    accepted = sum(row['verdict'] == 'accepted' for row in decisive)
    usage = db.execute('SELECT SUM(input_tokens),SUM(cached_input_tokens),SUM(output_tokens),SUM(cost_usd),COUNT(DISTINCT CASE WHEN cost_usd IS NOT NULL AND EXISTS(SELECT 1 FROM outcomes o WHERE o.attempt_id=usage.attempt_id) THEN attempt_id END) FROM usage WHERE (? IS NULL OR attempt_id IN (SELECT a.id FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE j.kind=?))', (kind,kind)).fetchone()
    cycles = db.execute("SELECT COUNT(*),SUM(CASE WHEN c.status='accepted' THEN 1 ELSE 0 END),SUM(MAX(0,c.completed-c.started)) FROM cycles c JOIN jobs j ON j.id=c.job_id WHERE c.completed IS NOT NULL AND (? IS NULL OR j.kind=?)", (kind,kind)).fetchone()
    return {
        'completed_cycles_with_timing': cycles[0], 'automatically_accepted_cycles': cycles[1] or 0,
        'total_cycle_wall_seconds': cycles[2],
        'cycle_wall_seconds_per_automatically_accepted_cycle': cycles[2] / cycles[1] if cycles[1] else None,
        'input_tokens': usage[0], 'cached_input_tokens': usage[1], 'output_tokens': usage[2],
        'recorded_cost_usd': usage[3], 'attempts_with_recorded_cost': usage[4],
        'cost_coverage': usage[4] / len(completed) if completed else None,
        'recorded_cost_per_accepted_attempt': usage[3] / accepted if accepted and usage[4] == len(completed) and usage[3] is not None else None,
        'execution_seconds_per_accepted_attempt': sum(max(0, row['finished'] - row['started']) for row in completed) / accepted if accepted else None,
        'reported_intervention_minutes_per_accepted_attempt': sum(row['intervention_minutes'] for row in reviewed) / accepted if accepted else None,
        'attempts': len(rows), 'completed_attempts': len(completed),
        'execution_successes': sum(row['status'] == 'succeeded' for row in completed),
        'interrupted_attempts': sum(row['status'] == 'interrupted' for row in completed),
        'reviewed_attempts': len(reviewed), 'decisively_reviewed_attempts': len(decisive),
        'accepted_attempts': accepted,
        'acceptance_rate': accepted / len(decisive) if decisive else None,
        'review_coverage': len(reviewed) / len(completed) if completed else None,
        'reported_intervention_minutes': sum(row['intervention_minutes'] for row in reviewed),
        'execution_seconds': sum(max(0, row['finished'] - row['started']) for row in completed),
    }


def terminate(process):
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        # poll reaps the leader, so killpg checks surviving descendants as well.
        process.poll()
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def execute(job, stop, db=None, heartbeat=None):
    payload = json.loads(job['payload'])
    if job['kind'] == 'http':
        if stop.is_set():
            raise InterruptedError('Worker stopping')
        request = urllib.request.Request(payload['url'], headers={'User-Agent': 'always-on-agent/0.1'})
        with urllib.request.urlopen(request, timeout=job['timeout']) as response:
            return f'HTTP {response.status} {payload["url"]}'
    if job['kind'] == 'command':
        command = payload['argv']
    else:
        prompt = memory.context(db, job) if db is not None else payload['prompt']
        command = ['codex', 'exec', '--json']
        if payload.get('model'):
            command += ['--model', payload['model']]
        if payload.get('sandbox'):
            command += ['--sandbox', payload['sandbox']]
        command += ['--', prompt]
    remaining = job.get('deadline', float('inf')) - time.time()
    if remaining <= 0:
        raise TimeoutError('Task deadline exhausted during preparation')
    effective_timeout = min(job['timeout'], remaining)
    # Spool to disk to keep verbose jobs from exhausting worker memory.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryDirectory(prefix='agent-receipts-') as receipt_dir:
        runner = str(Path(__file__).with_name('runner.py').resolve())
        environment = dict(os.environ)
        environment.update(job.get("_environment", {}))
        environment.update(payload.get("environment", {}))
        if db is not None and job['kind'] == 'codex':
            environment['ALWAYS_ON_AGENT_USAGE_PATH'] = str(Path(receipt_dir) / 'usage.jsonl')
        if db is not None and job.get('cycle_id'):
            environment['ALWAYS_ON_AGENT_OPERATION_KEY'] = durability.operation_key(db, job)
        process = subprocess.Popen([sys.executable, runner, *command], cwd=job['cwd'], stdout=output,
                                   stdin=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, env=environment)
        deadline = time.monotonic() + effective_timeout
        execution_error = None
        try:
            while process.poll() is None:
                if heartbeat is not None:
                    heartbeat()
                if stop.wait(0.1):
                    raise InterruptedError('Worker stopping')
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'Job exceeded {effective_timeout} seconds')
        except (InterruptedError, TimeoutError) as exc:
            execution_error = exc
        finally:
            # Also clean up descendants left behind by an exited command.
            terminate(process)
            if process.stdin:
                process.stdin.close()
        if db is not None and job['kind'] == 'codex':
            output.seek(0)
            receipts = Path(receipt_dir) / 'usage.jsonl'
            if receipts.exists():
                with receipts.open('rb') as stream:
                    evaluation.parse_usage(db, job['attempt_id'], stream, require_complete=True)
            else:
                with db:
                    db.execute('INSERT INTO usage_integrity VALUES(?,?,?)', (job['attempt_id'], 0, 'Receipt channel missing'))
            evaluation.parse_usage(db, job['attempt_id'], output, include_usage=False)
        output.seek(0, os.SEEK_END)
        output.seek(max(0, output.tell() - 16000))
        tail = output.read().decode(errors='replace')
        if execution_error:
            raise type(execution_error)(f'{execution_error}\n{tail}')
        if process.returncode:
            raise lifecycle.ExecutionError(f'Exit code {process.returncode}\n{tail}', process.returncode)
        return tail


def check_attempt(db, job, stop, heartbeat=None):
    payload = json.loads(job['payload'])
    if not payload.get('check') or stop.is_set():
        return None
    verification_key = job.get('_verification_key', f'attempt:{job["attempt_id"]}:initial')
    prior = db.execute('SELECT * FROM verification_runs WHERE key=?', (verification_key,)).fetchone()
    # Old attempts may predate verification-run receipts.
    if prior is None and '_verification_key' not in job:
        prior = db.execute('SELECT * FROM checks WHERE attempt_id=?', (job['attempt_id'],)).fetchone()
    evidence = f'verification run {verification_key}'
    if prior:
        if not db.execute('SELECT 1 FROM evaluations WHERE attempt_id=? AND evidence=?', (job['attempt_id'], evidence)).fetchone():
            evaluate(db, job['attempt_id'], prior['verdict'], 'predeclared-check', evidence, notes=prior['output'])
        category = prior['category'] if 'category' in prior.keys() else {'accepted':'accepted','rejected':'task_result','inconclusive':'checker_failure'}[prior['verdict']]
        return {'verdict': prior['verdict'], 'category': category, 'output': prior['output']}
    started = time.time()
    with db:
        lifecycle.trace(db, job['attempt_id'], 'verify', 'started', {'argv': payload['check']})
    workspace_root = Path(job['cwd'])
    for _ in Path(payload.get('_relative_cwd', '.')).parts:
        workspace_root = workspace_root.parent
    check_job = dict(job, kind='command', timeout=payload.get('check_timeout', 60),
                     payload=json.dumps({'argv': [a.replace('{python}', job.get('_python', sys.executable)).replace('{workspace}', str(workspace_root)) for a in payload['check']], 'environment': job.get('_environment', {})}))
    try:
        if payload.get('check_files') and memory.file_fingerprints(job['cwd'], payload['check_files']) != payload['check_fingerprints']:
            raise ValueError('Declared acceptance files changed; verification refused')
        output = execute(check_job, stop, heartbeat=heartbeat)
        verdict, category = 'accepted', 'accepted'
    except InterruptedError as exc:
        output, verdict, category = str(exc), 'inconclusive', 'verification_interrupted'
    except lifecycle.ExecutionError as exc:
        output = str(exc)
        # This is a declared checker contract, not a guess from an error message.
        if exc.exit_code == payload.get('check_reject_code', 1):
            verdict, category = 'rejected', 'task_result'
        else:
            verdict, category = 'inconclusive', 'checker_failure'
    except Exception as exc:
        output, verdict, category = str(exc), 'inconclusive', 'checker_failure'
    output = memory.redact(output[-16000:])
    with db:
        if job['interval'] is not None:
            db.execute('UPDATE jobs SET due=?,updated=? WHERE id=?', (time.time() + job['interval'], time.time(), job['id']))
        db.execute('INSERT INTO verification_runs VALUES(?,?,?,?,?,?,?,?)',
                   (verification_key, job['attempt_id'], json.dumps(payload['check']), started, time.time(), verdict, category, output))
        db.execute('INSERT OR IGNORE INTO checks VALUES(?,?,?,?,?,?)',
                   (job['attempt_id'], json.dumps(payload['check']), started, time.time(), verdict, output))
        lifecycle.trace(db, job['attempt_id'], 'verify', 'completed', {'verdict': verdict, 'category': category, 'output': output[-3000:]})
    evaluate(db, job['attempt_id'], verdict, 'predeclared-check',
             evidence, notes=output)
    return {'verdict': verdict, 'category': category, 'output': output}


def beat(db, run_id):
    now = time.time()
    previous = db.execute('SELECT heartbeat FROM worker_runs WHERE id=?', (run_id,)).fetchone()[0]
    if now - previous >= 30:
        with db:
            db.execute('UPDATE worker_runs SET heartbeat=? WHERE id=?', (now, run_id))
            db.execute('INSERT INTO heartbeats(run_id,observed) VALUES(?,?)', (run_id, now))


def worker_loop(db, db_path, stop, poll=1, lane='all'):
    now = time.time()
    with db:
        run_id = db.execute('INSERT INTO worker_runs(pid,started,heartbeat,lane) VALUES(?,?,?,?)', (os.getpid(), now, now, lane)).lastrowid
        db.execute('INSERT INTO heartbeats(run_id,observed) VALUES(?,?)', (run_id, now))
    try:
        last_event = db.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
        LOG.info('Worker ready; lane=%s database=%s', lane, db_path)
        while not stop.is_set():
            beat(db, run_id)
            job = claim(db, lane)
            if not job:
                stop.wait(poll)
                continue
            lifecycle.process(db, job, durability.Stop(stop, db, job['id']), lambda: beat(db, run_id))
            last_event = evaluation.notify(db, last_event, lane=lane)
    finally:
        with db:
            db.execute('UPDATE worker_runs SET heartbeat=?,stopped=? WHERE id=?', (time.time(), time.time(), run_id))


def run(db, db_path, stop, poll=1):
    lock_path = str(Path(db_path).expanduser().resolve()) + '.lock'
    with open(lock_path, 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A worker is already running for this database') from None
        durability.recover(db)
        errors = []
        def monitor():
            connection = None
            try:
                connection = connect(db_path)
                worker_loop(connection, db_path, stop, poll, 'monitor')
            except Exception as exc:
                errors.append(exc)
                stop.set()
            finally:
                if connection:
                    connection.close()
        thread = threading.Thread(target=monitor, name='http-monitor', daemon=True)
        thread.start()
        try:
            worker_loop(db, db_path, stop, poll, 'work')
        finally:
            stop.set()
            thread.join(timeout=15)
        if errors:
            raise RuntimeError(f'Monitor worker failed: {errors[0]}')



def positive(value):
    result = float(value)
    if not 0 < result < float('inf'):
        raise argparse.ArgumentTypeError('must be a finite positive number')
    return result


def nonnegative(value):
    result = int(value)
    if result < 0:
        raise argparse.ArgumentTypeError('must be nonnegative')
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__ or 'Durable local agent')
    parser.add_argument('--db', default='.agent/jobs.sqlite3', help='SQLite database path (default: .agent/jobs.sqlite3)')
    commands = parser.add_subparsers(dest='action', required=True)
    worker = commands.add_parser('run', help='Run the worker until interrupted')
    worker.add_argument('--notify', action='store_true', help='Enable macOS desktop notifications for failure/recovery events')
    worker.add_argument('--poll', type=positive, default=1)
    for name in ('exec', 'task', 'watch'):
        sub = commands.add_parser(name)
        sub.add_argument('--key', help='Idempotent submission key; reuse only for the same request')
        sub.add_argument('--retry-policy', choices=['safe','never'], help='Declare whether execution is safe to repeat; commands/coding default to never')
        sub.add_argument('--in-place', action='store_true', help='Explicitly run coding in the source checkout instead of an isolated worktree')
        sub.add_argument('--base-ref', help='Explicit committed snapshot for isolated coding, e.g. HEAD')
        sub.add_argument('--task-timeout', type=positive, help='Total wall-time budget across execution, checks, retries and repairs')
        sub.add_argument('--max-tokens', type=nonnegative, help='Reported input + output token budget across this task cycle')
        sub.add_argument('--repairs', type=nonnegative, default=0, help='Maximum coding repair rounds after checker rejection')
        sub.add_argument('--harness', type=int, help='Pin an immutable harness version')
        sub.add_argument('--check-reject-code', type=nonnegative, default=1, help='Checker exit code that definitively rejects the result; other failures are inconclusive')
        sub.add_argument('--check-file', action='append', help='Relative acceptance file whose fingerprint must remain unchanged; repeat as needed')
        sub.add_argument('--check', help='Predeclared acceptance command as a JSON argv array')
        sub.add_argument('--check-timeout', type=positive, default=60)
        sub.add_argument('--sandbox', choices=['read-only', 'workspace-write'], help='Explicit Codex sandbox for this job')
        sub.add_argument('--provider-key', default='codex:default', help='Account admission key; never use to bypass provider restrictions')
        sub.add_argument('--model', help='Optional Codex model override; leaves global configuration unchanged')
        sub.add_argument('--no-memory', action='store_true', help='Disable lesson retrieval for this job')
        sub.add_argument('--acceptance', help='Define success before execution; saved with each attempt')
        sub.add_argument('--cwd', default=os.getcwd())
        sub.add_argument('--interval', type=positive, help='Repeat after each completed cycle, in seconds')
        sub.add_argument('--timeout', type=positive, default=300 if name != 'watch' else 10)
        sub.add_argument('--retries', type=nonnegative, default=2, help='Execution retry cap when --retry-policy safe is declared')
        if name == 'exec':
            sub.add_argument('argv', nargs=argparse.REMAINDER)
        elif name == 'task':
            sub.add_argument('prompt')
        else:
            sub.add_argument('url')
    commands.add_parser('list', help='Show jobs as JSON')
    hist = commands.add_parser('history', help='Show attempts and their latest evaluations')
    hist.add_argument('--job', type=int)
    reviews = commands.add_parser('evaluations', help='Show the complete append-only review history')
    reviews.add_argument('--attempt', type=int)
    metric_command = commands.add_parser('metrics', help='Summarize execution and reviewed acceptance separately')
    metric_command.add_argument('--kind',choices=['codex','command','http'])
    review = commands.add_parser('evaluate', help='Append an evidence-backed attempt evaluation')
    review.add_argument('attempt', type=int)
    review.add_argument('--verdict', required=True, choices=['accepted', 'rejected', 'inconclusive'])
    review.add_argument('--reviewer', required=True)
    review.add_argument('--evidence', required=True)
    review.add_argument('--notes', default='')
    review.add_argument('--intervention-minutes', type=float, default=0)
    from .operations import configure, dispatch
    configure(commands)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    db = connect(args.db)
    try:
        if dispatch(args, db, parser):
            return
        if args.action == 'run':
            if args.notify:
                os.environ['ALWAYS_ON_AGENT_NOTIFY'] = '1'
            stop = threading.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: stop.set())
            run(db, args.db, stop, args.poll)
        elif args.action == 'history':
            print(json.dumps(history(db, args.job), indent=2))
        elif args.action == 'evaluations':
            print(json.dumps([dict(row) for row in db.execute(
                'SELECT * FROM evaluations WHERE (? IS NULL OR attempt_id=?) ORDER BY id',
                (args.attempt, args.attempt))], indent=2))
        elif args.action == 'metrics':
            print(json.dumps(metrics(db,args.kind), indent=2))
        elif args.action == 'evaluate':
            try:
                print(evaluate(db, args.attempt, args.verdict, args.reviewer, args.evidence,
                               args.notes, args.intervention_minutes))
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == 'list':
            print(json.dumps([dict(row) for row in db.execute('SELECT * FROM jobs ORDER BY id')], indent=2))
        else:
            if not Path(args.cwd).is_dir():
                parser.error('--cwd must be an existing directory')
            if args.action == 'exec':
                argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
                if not argv:
                    parser.error('exec requires a command after --')
                kind, payload = 'command', {'argv': argv}
            elif args.action == 'task':
                kind, payload = 'codex', {'prompt': args.prompt}
            else:
                if not args.url.startswith(('http://', 'https://')):
                    parser.error('watch requires an http:// or https:// URL')
                kind, payload = 'http', {'url': args.url}
            payload.update(provider_key=args.provider_key, no_memory=args.no_memory, check_timeout=args.check_timeout, model=args.model, sandbox=args.sandbox,
                           task_timeout=args.task_timeout, max_tokens=args.max_tokens, repairs=args.repairs, check_reject_code=args.check_reject_code, check_files=args.check_file)
            if kind == 'codex':
                payload.update(isolate=not args.in_place, base_ref=args.base_ref)
            if args.retry_policy is not None:
                payload['retry_policy'] = args.retry_policy
            if args.harness is not None:
                payload['harness_id'] = args.harness
            if args.check_reject_code == 0:
                parser.error('--check-reject-code must be nonzero')
            if args.check:
                try:
                    payload['check'] = json.loads(args.check)
                    if not isinstance(payload['check'], list) or not payload['check'] or not all(isinstance(x, str) for x in payload['check']):
                        raise ValueError('check must be a nonempty JSON array of strings')
                except ValueError as exc:
                    parser.error(str(exc))
            try:
                print(enqueue(db, kind, payload, args.cwd, interval=args.interval, timeout=args.timeout, retries=args.retries, acceptance=args.acceptance, key=args.key))
            except ValueError as exc:
                parser.error(str(exc))
    finally:
        db.close()


if __name__ == '__main__':
    main()

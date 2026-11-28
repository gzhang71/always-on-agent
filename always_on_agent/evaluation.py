"""Usage receipts, predeclared checks, and local operational events."""
import json
import math
import os
import logging
import subprocess
import sys
import time

from .memory import redact


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS attempt_sequence (singleton INTEGER PRIMARY KEY CHECK(singleton=1), value INTEGER NOT NULL);
        INSERT INTO attempt_sequence SELECT 1,COALESCE(MAX(id),0) FROM attempts WHERE true
            ON CONFLICT(singleton) DO UPDATE SET value=MAX(value,excluded.value);
        CREATE TABLE IF NOT EXISTS worker_runs (
            id INTEGER PRIMARY KEY, pid INTEGER NOT NULL, started REAL NOT NULL,
            heartbeat REAL NOT NULL, stopped REAL);
        CREATE TABLE IF NOT EXISTS heartbeats (
            id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES worker_runs(id), observed REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS attempt_specs (
            attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id), spec TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS checks (
            attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id),
            argv TEXT NOT NULL, started REAL NOT NULL, finished REAL NOT NULL,
            verdict TEXT NOT NULL, output TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS usage_integrity (attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id), complete INTEGER NOT NULL, detail TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS usage (
            id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
            created REAL NOT NULL, source TEXT NOT NULL, input_tokens INTEGER,
            cached_input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL);
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            attempt_id INTEGER NOT NULL REFERENCES attempts(id), created REAL NOT NULL,
            kind TEXT NOT NULL, detail TEXT NOT NULL);
    ''')
    if 'lane' not in {row[1] for row in db.execute('PRAGMA table_info(worker_runs)')}:
        try:
            db.execute("ALTER TABLE worker_runs ADD COLUMN lane TEXT NOT NULL DEFAULT 'legacy'")
        except Exception:
            if 'lane' not in {row[1] for row in db.execute('PRAGMA table_info(worker_runs)')}:
                raise
    db.commit()
    for table in ('usage_integrity', 'heartbeats', 'attempt_specs', 'checks', 'usage', 'events', 'contexts', 'memory_events'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")


def receipt(db, attempt_id, source, cost_usd=None, **tokens):
    if set(tokens)-{'input_tokens','cached_input_tokens','output_tokens'}:
        raise ValueError('Unknown token receipt field')
    if cost_usd is not None and (isinstance(cost_usd,bool) or not isinstance(cost_usd,(int,float))):
        raise ValueError('Cost must be a numeric value, not a boolean')
    if not source.strip():
        raise ValueError('Usage source required')
    if db.execute('SELECT 1 FROM attempts WHERE id=?', (attempt_id,)).fetchone() is None:
        raise ValueError('Attempt not found')
    if cost_usd is not None and (not math.isfinite(cost_usd) or cost_usd < 0):
        raise ValueError('Cost must be finite and nonnegative')
    for value in tokens.values():
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ValueError('Token counts must be nonnegative integers')
    with db:
        cursor = db.execute('''INSERT INTO usage(attempt_id,created,source,input_tokens,cached_input_tokens,output_tokens,cost_usd)
            SELECT ?,?,?,?,?,?,?
            WHERE ? IS NULL OR NOT EXISTS (
                SELECT 1 FROM usage WHERE attempt_id=? AND source=? AND cost_usd IS NOT NULL
            )''', (attempt_id, time.time(), source,
            tokens.get('input_tokens'), tokens.get('cached_input_tokens'), tokens.get('output_tokens'), cost_usd,
            cost_usd, attempt_id, source))
        if cursor.rowcount == 0:
            raise ValueError('Cost receipt already recorded for attempt and source')



def parse_usage(db, attempt_id, stream, include_usage=True, require_complete=False):
    # Ignore unknown event types. No price inference: provider/model billing varies.
    complete = False
    for line in stream:
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get('type') == 'agent.usage_complete':
            complete = event.get('complete') is True
        if event.get('type') == 'agent.output_truncated':
            from .lifecycle import trace
            with db:
                trace(db, attempt_id, 'output', 'truncated', {'dropped_bytes':event.get('dropped_bytes')})
        if event.get('type') in ('item.started', 'item.completed'):
            item = event.get('item', {})
            if isinstance(item, dict):
                from .lifecycle import trace
                detail = {key: item[key] for key in ('id', 'type', 'status', 'exit_code', 'command', 'name') if key in item}
                if isinstance(item.get('aggregated_output'), str):
                    detail['output_excerpt'] = item['aggregated_output'][-1000:]
                with db:
                    trace(db, attempt_id, 'tool' if item.get('type') != 'agent_message' else 'model', event['type'], detail)
        if event.get('type') in ('turn.failed', 'error'):
            from .lifecycle import trace
            with db:
                trace(db, attempt_id, 'model', event['type'], {'error': str(event.get('error', event.get('message', '')))[:3000]})
        if not include_usage or event.get('type') != 'turn.completed':
            continue
        usage = event.get('usage', {})
        if not isinstance(usage, dict):
            continue
        tokens = {key: usage.get(key) for key in ('input_tokens', 'cached_input_tokens', 'output_tokens')}
        if all(value is None for value in tokens.values()):
            continue
        try:
            receipt(db, attempt_id, 'codex-json', **tokens)
        except ValueError:
            continue

    if require_complete:
        with db:
            db.execute('INSERT INTO usage_integrity VALUES(?,?,?)', (attempt_id, int(complete), 'Independent receipt channel'))


def transition(db, job, error):
    previous = db.execute('SELECT kind FROM events WHERE job_id=? ORDER BY id DESC LIMIT 1', (job['id'],)).fetchone()
    kind = 'failure' if error else 'recovery'
    # Emit only state changes; a healthy initial check is not a recovery.
    if (previous is None and not error) or (previous and previous['kind'] == kind):
        return
    db.execute('INSERT INTO events(job_id,attempt_id,created,kind,detail) VALUES(?,?,?,?,?)',
               (job['id'], job['attempt_id'], time.time(), kind, redact(str(error or 'Job succeeded after failure')[-2000:])))


def notify(db, after=0, lane="all"):
    events = [dict(row) for row in db.execute("SELECT e.* FROM events e JOIN jobs j ON j.id=e.job_id WHERE e.id>? AND (?='all' OR (?='monitor' AND j.kind='http') OR (?='work' AND j.kind!='http')) ORDER BY e.id", (after, lane, lane, lane))]
    for event in events:
        logging.getLogger('agent').warning('Job %s %s: %s', event['job_id'], event['kind'], event['detail'])
        if os.environ.get('ALWAYS_ON_AGENT_NOTIFY') == '1' and sys.platform == 'darwin':
            # Values are argv data, never interpolated as AppleScript code.
            script = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run'
            try:
                subprocess.run(['osascript', '-e', script, f'Job {event["job_id"]}: {event["kind"]}',
                                'Always-on agent'], timeout=5, capture_output=True)
            except (OSError, subprocess.SubprocessError):
                logging.getLogger('agent').warning('Desktop notification delivery failed')
    return events[-1]['id'] if events else after

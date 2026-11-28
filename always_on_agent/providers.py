"""Account-scoped admission control; never switch credentials to bypass a limit."""
import json
import random
import time


def schema(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS provider_state (
        key TEXT PRIMARY KEY, category TEXT NOT NULL, until REAL NOT NULL,
        failures INTEGER NOT NULL, detail TEXT NOT NULL, updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS provider_events (
        id INTEGER PRIMARY KEY, key TEXT NOT NULL, category TEXT NOT NULL, created REAL NOT NULL);''')
    for operation in ('UPDATE', 'DELETE'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_provider_events_{operation} BEFORE {operation} ON provider_events BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")


def classify(output):
    # Only typed CLI error events count; ordinary model prose is not a signal.
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(event, dict) or event.get('type') not in ('error', 'turn.failed'):
            continue
        error = event.get('error', event)
        if not isinstance(error, dict):
            continue
        message = str(error.get('message', '')).lower()
        code = str(error.get('code', '')).lower()
        status = error.get('status', error.get('status_code'))
        if code in ('insufficient_quota', 'usage_limit_reached') or "you've hit your usage limit" in message or 'insufficient quota' in message:
            return 'quota'
        if status in (401, 403) or code in ('invalid_api_key', 'authentication_error') or 'please log in' in message:
            return 'auth'
        if status == 429 or code in ('rate_limit_exceeded', 'rate_limit_error'):
            return 'throttle'
        if status in (500, 502, 503, 504) or code in ('server_error', 'service_unavailable'):
            return 'outage'
    return None


def blocked(db, payload):
    row = db.execute('SELECT * FROM provider_state WHERE key=?', (payload.get('provider_key', 'codex:default'),)).fetchone()
    return bool(row and (row['category'] in ('quota', 'auth') or row['until'] > time.time()))


def record(db, payload, category, detail):
    key = payload.get('provider_key', 'codex:default')
    row = db.execute('SELECT failures FROM provider_state WHERE key=?', (key,)).fetchone()
    failures = row[0] + 1 if row else 1
    until = time.time() + min(900, 15 * 2 ** min(failures - 1, 6)) * random.uniform(.9, 1.1)
    with db:
        db.execute('INSERT INTO provider_events(key,category,created) VALUES(?,?,?)', (key, category, time.time()))
        db.execute('INSERT OR REPLACE INTO provider_state VALUES(?,?,?,?,?,?)',
                   (key, category, until, failures, detail[-3000:], time.time()))


def resume(db, key):
    with db:
        db.execute('INSERT INTO provider_events(key,category,created) VALUES(?,?,?)', (key, 'operator_resume', time.time()))
        db.execute('DELETE FROM provider_state WHERE key=?', (key,))


def succeeded(db, payload):
    key = payload.get('provider_key', 'codex:default')
    with db:
        row = db.execute('SELECT category FROM provider_state WHERE key=?', (key,)).fetchone()
        if row and row[0] not in ('quota', 'auth'):
            db.execute('DELETE FROM provider_state WHERE key=?', (key,))
            db.execute('INSERT INTO provider_events(key,category,created) VALUES(?,?,?)', (key, 'recovered', time.time()))

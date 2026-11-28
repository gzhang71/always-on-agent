"""Immutable, bounded harness variants. Evaluation and adoption are explicit."""
import hashlib
import json
import time

BASE = {'instructions': '', 'memory_limit': 5, 'memory_budget': 6000}


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS harnesses (
            id INTEGER PRIMARY KEY, created REAL NOT NULL, parent INTEGER REFERENCES harnesses(id),
            config TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, rationale TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS harness_adoptions (
            id INTEGER PRIMARY KEY, created REAL NOT NULL, scope TEXT NOT NULL,
            harness_id INTEGER NOT NULL REFERENCES harnesses(id), actor TEXT NOT NULL,
            evidence TEXT NOT NULL);
    ''')
    config = json.dumps(BASE, sort_keys=True)
    db.execute('INSERT OR IGNORE INTO harnesses(created,config,digest,rationale) VALUES(?,?,?,?)',
               (time.time(), config, hashlib.sha256(config.encode()).hexdigest(), 'Initial bounded harness'))
    db.commit()
    for table in ('harnesses', 'harness_adoptions'):
        for operation in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")


def get(db, ident=None):
    ident = 1 if ident is None else ident
    if type(ident) is not int or ident < 1:
        raise ValueError('Harness ID must be a positive integer')
    row = db.execute('SELECT * FROM harnesses WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise ValueError('Harness version does not exist')
    result = dict(row)
    result['config'] = json.loads(row['config'])
    return result


def propose(db, parent, changes, rationale):
    if set(changes) - set(BASE):
        raise ValueError('Only instructions, memory_limit, and memory_budget are editable')
    config = dict(get(db, parent)['config'], **changes)
    if (not isinstance(config['instructions'], str) or len(config['instructions']) > 4000
            or type(config['memory_limit']) is not int or not 0 <= config['memory_limit'] <= 5
            or type(config['memory_budget']) is not int or not 0 <= config['memory_budget'] <= 6000
            or not rationale.strip()):
        raise ValueError('Invalid bounded harness configuration or missing rationale')
    encoded = json.dumps(config, sort_keys=True)
    with db:
        db.execute('INSERT OR IGNORE INTO harnesses(created,parent,config,digest,rationale) VALUES(?,?,?,?,?)',
                   (time.time(), parent, encoded, hashlib.sha256(encoded.encode()).hexdigest(), rationale))
    return db.execute('SELECT id FROM harnesses WHERE config=?', (encoded,)).fetchone()[0]


def active(db, scope):
    row = db.execute('SELECT harness_id FROM harness_adoptions WHERE scope=? ORDER BY id DESC LIMIT 1', (scope,)).fetchone()
    return row[0] if row else 1


def adopt(db, ident, scope, actor, evidence):
    # Adoption never rewrites the version pinned to an already queued job.
    get(db, ident)
    if not actor.strip() or not evidence.strip():
        raise ValueError('Actor and held-out evaluation evidence required')
    with db:
        db.execute('INSERT INTO harness_adoptions(created,scope,harness_id,actor,evidence) VALUES(?,?,?,?,?)',
                   (time.time(), scope, ident, actor, evidence))


def rollback(db, ident, scope, actor, reason):
    previous = db.execute('SELECT 1 FROM harness_adoptions WHERE scope=? AND harness_id=?', (scope, ident)).fetchone()
    if ident != 1 and previous is None:
        raise ValueError('Rollback target must be the baseline or a previously adopted version for this scope')
    adopt(db, ident, scope, actor, 'Rollback: ' + reason if reason.strip() else '')
    return {'active': ident, 'scope': scope}


def reflect(db):
    counts = {}
    for row in db.execute("SELECT detail FROM traces WHERE (phase='execute' AND kind='failed') OR (phase='verify' AND kind='completed')"):
        category = json.loads(row['detail']).get('category')
        if category and category != 'accepted':
            counts[category] = counts.get(category, 0) + 1
    suggestions = []
    for category, count in sorted(counts.items()):
        if count < 2:
            continue
        if category in ('infrastructure', 'checker_failure', 'timeout'):
            action = 'Investigate the environment, checker contract, or timeout before changing task instructions'
        elif category == 'task_result':
            action = 'Review paired failure traces; propose one task-procedure or retrieval change and test on held-out fixtures'
        else:
            action = 'Inspect failure evidence before proposing a harness change'
        suggestions.append({'category': category, 'occurrences': count, 'suggested_action': action})
    return {'failure_counts': counts, 'suggestions': suggestions,
            'policy': 'Reflection is diagnostic only. It neither promotes lessons nor edits or adopts a harness.'}


def engine_digest():
    from pathlib import Path
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ('cli.py', 'memory.py', 'evaluation.py', 'harness.py', 'lifecycle.py', 'runner.py', 'pilot.py', 'durability.py', 'workspaces.py', 'capture.py', 'feedback.py', 'trials.py', 'providers.py', 'contracts.py', 'verification.py', 'review.py'):
        digest.update(name.encode())
        digest.update((root / name).read_bytes())
    return digest.hexdigest()

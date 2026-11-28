"""Explicit evidence about whether retrieved memory helped a particular attempt."""
import json
import time

from .memory import redact


def schema(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS memory_feedback (
        id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id),
        lesson_id INTEGER NOT NULL REFERENCES lessons(id), created REAL NOT NULL,
        verdict TEXT NOT NULL, actor TEXT NOT NULL, evidence TEXT NOT NULL);''')
    for op in ('UPDATE','DELETE'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_memory_feedback_{op} BEFORE {op} ON memory_feedback BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")


def record(db, attempt_id, lesson_id, verdict, actor, evidence):
    if verdict not in ('helpful','confirmed','irrelevant','misleading') or not actor.strip() or not evidence.strip():
        raise ValueError('A valid verdict, actor and concrete evidence are required')
    context = db.execute('SELECT lesson_ids FROM contexts WHERE attempt_id=?', (attempt_id,)).fetchone()
    if context is None or lesson_id not in json.loads(context[0]):
        raise ValueError('Lesson was not retrieved for this attempt')
    with db:
        return db.execute('INSERT INTO memory_feedback(attempt_id,lesson_id,created,verdict,actor,evidence) VALUES(?,?,?,?,?,?)',
                          (attempt_id,lesson_id,time.time(),verdict,actor,redact(evidence[:4000]))).lastrowid


def misleading(db, lesson_id):
    approved = db.execute("SELECT COALESCE(MAX(created),0) FROM memory_events WHERE lesson_id=? AND action='approve'", (lesson_id,)).fetchone()[0]
    rows = db.execute('''SELECT f.verdict FROM memory_feedback f WHERE f.lesson_id=? AND f.created>?
        AND f.id=(SELECT MAX(id) FROM memory_feedback WHERE attempt_id=f.attempt_id AND lesson_id=f.lesson_id)''', (lesson_id, approved))
    return any(row[0] == 'misleading' for row in rows)


def report(db):
    reads = {}
    for row in db.execute('SELECT lesson_ids FROM contexts'):
        for ident in json.loads(row[0]):
            reads[ident] = reads.get(ident,0)+1
    output = []
    for lesson in db.execute('SELECT id,status FROM lessons ORDER BY id'):
        counts = {}
        for row in db.execute('''SELECT f.verdict,COUNT(*) FROM memory_feedback f WHERE f.lesson_id=?
            AND f.id=(SELECT MAX(id) FROM memory_feedback WHERE attempt_id=f.attempt_id AND lesson_id=f.lesson_id)
            GROUP BY f.verdict''', (lesson['id'],)):
            counts[row[0]] = row[1]
        total = sum(counts.values())
        output.append({'lesson':lesson['id'],'status':lesson['status'],'retrievals':reads.get(lesson['id'],0),
                       'reviewed_retrievals':total,'feedback':counts,'feedback_coverage':total/reads[lesson['id']] if reads.get(lesson['id']) else None})
    return output

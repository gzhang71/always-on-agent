"""Runtime Git worktrees: isolated task branches and persistent patch artifacts."""
import hashlib
from pathlib import Path
import subprocess
import time


def git(root, *args):
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace').strip() or 'Git operation failed')
    return result.stdout


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS workspaces (
            cycle_id INTEGER PRIMARY KEY REFERENCES cycles(id), source TEXT NOT NULL,
            base TEXT NOT NULL, path TEXT NOT NULL, branch TEXT NOT NULL, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS artifact_revisions (
            id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts(id), path TEXT NOT NULL,
            digest TEXT NOT NULL, bytes INTEGER NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS artifacts (
            attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id), path TEXT NOT NULL,
            digest TEXT NOT NULL, bytes INTEGER NOT NULL, created REAL NOT NULL);
    ''')
    for table in ('artifacts','artifact_revisions'):
        for op in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")


def pin(payload, scope):
    root = Path(git(scope, 'rev-parse', '--show-toplevel').decode().strip()).resolve()
    if not payload.get('base_ref') and git(root, 'status', '--porcelain').strip():
        raise ValueError('Commit source changes first, or explicitly select --base-ref HEAD for a committed snapshot')
    base = git(root, 'rev-parse', '--verify', f'{payload.get("base_ref") or "HEAD"}^{{commit}}').decode().strip()
    payload['_source_root'], payload['_source_scope'] = str(root), str(Path(scope).resolve())
    payload['_base_commit'] = base
    payload['_relative_cwd'] = str(Path(scope).resolve().relative_to(root))
    if payload.get('check_files'):
        hashes = {}
        for name in payload['check_files']:
            path = Path(payload['_relative_cwd']) / name
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('Acceptance file must be relative and inside scope')
            content = git(root, 'show', f'{base}:{path.as_posix()}')
            hashes[name] = hashlib.sha256(content).hexdigest()
        payload['check_fingerprints'] = hashes


def prepare(db, job):
    import json
    payload = json.loads(job['payload'])
    if job['kind'] != 'codex' or not payload.get('isolate'):
        return job
    row = db.execute('SELECT * FROM workspaces WHERE cycle_id=?', (job['cycle_id'],)).fetchone()
    database = Path(db.execute('PRAGMA database_list').fetchone()[2])
    if row is None:
        identity = db.execute('SELECT value FROM agent_identity WHERE id=1').fetchone()[0][:10]
        path = database.parent / 'workspaces' / identity / str(job['cycle_id'])
        branch = f'codex/agent-{identity}-{job["cycle_id"]}'
        with db:
            db.execute('INSERT INTO workspaces VALUES(?,?,?,?,?,?)',
                       (job['cycle_id'], payload['_source_root'], payload['_base_commit'], str(path), branch, 'creating'))
        row = db.execute('SELECT * FROM workspaces WHERE cycle_id=?', (job['cycle_id'],)).fetchone()
    if row['state'] == 'released':
        raise ValueError('Workspace has been released')
    path = Path(row['path'])
    if not path.exists():
        if row['state'] == 'ready':
            raise ValueError('Recorded workspace is missing; refusing to recreate and lose task changes')
        path.parent.mkdir(parents=True, exist_ok=True)
        # Standalone runtime cannot depend on a desktop-app worktree tool.
        branches = git(row['source'], 'branch', '--list', row['branch']).strip()
        if branches:
            git(row['source'], 'worktree', 'add', str(path), row['branch'])
        else:
            git(row['source'], 'worktree', 'add', '-b', row['branch'], str(path), row['base'])
    if git(path, 'branch', '--show-current').decode().strip() != row['branch']:
        raise ValueError('Workspace branch changed; operator review required')
    actual = git(path, 'rev-parse', '--show-toplevel').decode().strip()
    if Path(actual).resolve() != path.resolve():
        raise ValueError('Unexpected workspace path')
    with db:
        db.execute("UPDATE workspaces SET state='ready' WHERE cycle_id=?", (job['cycle_id'],))
    prepared = dict(job, cwd=str(path / payload['_relative_cwd']))
    return prepared


def capture(db, job):
    row = db.execute('SELECT * FROM workspaces WHERE cycle_id=?', (job['cycle_id'],)).fetchone()
    if row is None:
        return
    root = Path(row['path'])
    # Stage only inside the job-owned worktree so new files appear in the patch.
    git(root, 'add', '-A')
    patch = git(root, 'diff', '--binary', row['base'])
    database = Path(db.execute('PRAGMA database_list').fetchone()[2])
    digest=hashlib.sha256(patch).hexdigest()
    previous=db.execute('SELECT digest FROM artifact_revisions WHERE attempt_id=? ORDER BY id DESC LIMIT 1',(job['attempt_id'],)).fetchone()
    if previous and previous[0]==digest:
        return
    path = database.parent / 'artifacts' / f'attempt-{job["attempt_id"]}-{time.time_ns()}.patch'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(patch)
    path.chmod(0o600)
    with db:
        values=(job['attempt_id'],str(path),digest,len(patch),time.time())
        db.execute('INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?,?)',values)
        db.execute('INSERT INTO artifact_revisions(attempt_id,path,digest,bytes,created) VALUES(?,?,?,?,?)',values)


def release(db, cycle_id):
    row = db.execute('SELECT w.*,c.status FROM workspaces w JOIN cycles c ON c.id=w.cycle_id WHERE w.cycle_id=?', (cycle_id,)).fetchone()
    if row is None or row['status'] == 'active':
        raise ValueError('Only finished-cycle workspaces can be archived and removed')
    attempt = db.execute('SELECT MAX(attempt_id) FROM attempt_cycles WHERE cycle_id=?', (cycle_id,)).fetchone()[0]
    # Snapshot current changes, including any operator review edits, before removal.
    root = Path(row['path'])
    if root.exists():
        git(root, 'add', '-A')
        patch = git(root, 'diff', '--binary', row['base'])
        archive = Path(db.execute('PRAGMA database_list').fetchone()[2]).parent / 'artifacts' / f'cycle-{cycle_id}-release-{time.time_ns()}.patch'
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(patch)
        archive.chmod(0o600)
        git(row['source'], 'worktree', 'remove', '--force', str(root))
    else:
        archive = None
    with db:
        db.execute("UPDATE workspaces SET state='released' WHERE cycle_id=?", (cycle_id,))
    return {'cycle': cycle_id, 'archive': str(archive) if archive else None, 'branch': row['branch']}

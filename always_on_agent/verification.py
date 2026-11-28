"""Replay the exact recorded artifact, then run pinned quality gates."""
import fnmatch
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from . import contracts, memory, workspaces


def verify(db, job, stop, heartbeat=None):
    from .cli import execute, evaluate
    from .lifecycle import ExecutionError
    payload = json.loads(job['payload'])
    if job['kind'] != 'codex' or not payload.get('isolate'):
        return {'category': 'accepted', 'verdict': 'accepted', 'output': 'Fresh replay not applicable'}
    def artifact_failure(message):
        evaluate(db, job['attempt_id'], 'inconclusive', 'fresh-patch-quality',
                 f'fresh artifact failure: {message}', notes=message)
        return {'category': 'artifact_failure', 'verdict': 'inconclusive', 'output': message}
    artifact = db.execute('SELECT * FROM artifact_revisions WHERE attempt_id=? ORDER BY id DESC LIMIT 1', (job['attempt_id'],)).fetchone()
    if not artifact:
        return artifact_failure('Missing saved patch')
    try:
        patch = Path(artifact['path']).read_bytes()
    except OSError as exc:
        return artifact_failure(f'Saved patch unavailable: {exc}')
    if hashlib.sha256(patch).hexdigest() != artifact['digest']:
        return artifact_failure('Saved patch digest mismatch')
    key = f'fresh:{job["attempt_id"]}:{artifact["digest"]}:{payload.get("_contract_digest", "legacy")}:{job.get("_verification_key", "initial")}'
    prior = db.execute('SELECT * FROM verification_runs WHERE key=?', (key,)).fetchone()
    if prior:
        if not db.execute('SELECT 1 FROM evaluations WHERE attempt_id=? AND evidence=?', (job['attempt_id'], key)).fetchone():
            evaluate(db, job['attempt_id'], prior['verdict'], 'fresh-patch-quality', key, notes=prior['output'])
        return dict(prior)
    started = time.time()
    logs, commands = [], []
    category, verdict = 'checker_failure', 'inconclusive'
    env_path = None
    try:
        with tempfile.TemporaryDirectory(prefix='agent-replay-') as directory:
            root = Path(directory) / 'repo'
            # Shared objects are immutable; index, checkout and untracked state are new.
            result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', 'clone', '--shared', '--no-checkout', '--', payload['_source_root'], str(root)], capture_output=True, timeout=30)
            if result.returncode:
                raise ValueError(result.stderr.decode(errors='replace'))
            workspaces.git(root, '-c', 'core.hooksPath=/dev/null', 'checkout', '--detach', payload['_base_commit'])
            if patch:
                saved_patch = Path(directory) / 'changes.patch'
                saved_patch.write_bytes(patch)
                workspaces.git(root, 'apply', '--binary', '--', str(saved_patch))
            workspaces.git(root, 'add', '-A')
            changed = workspaces.git(root, 'diff', '--name-only', '-z', payload['_base_commit']).decode().split('\0')
            changed = [p for p in changed if p]
            contract = payload.get('_contract', {})
            if len(changed) > contract.get('max_changed_files', 50):
                raise ValueError('Changed-file limit exceeded')
            baseline = set(workspaces.git(root, 'ls-tree', '-r', '--name-only', payload['_base_commit']).decode().splitlines())
            for path in changed:
                if path == 'agent-contract.toml':
                    raise ValueError('The pinned environment/quality contract cannot be changed by a task')
                allowed = contract.get('allowed_paths', [])
                if allowed and not any(fnmatch.fnmatchcase(path, p) for p in allowed):
                    raise ValueError(f'Unrelated change outside allowed_paths: {path}')
                name = Path(path).name
                is_test = any(part.lower() in ('test', 'tests', '__tests__') for part in Path(path).parts) or name.startswith('test_') or '.test.' in name or '.spec.' in name or name.endswith(('_test.py', '_test.go', 'Test.java'))
                if path in baseline and is_test and not any(fnmatch.fnmatchcase(path, p) for p in contract.get('allow_test_changes', [])):
                    raise ValueError(f'Existing test changed without a pinned exception: {path}')
            cwd = root / payload['_relative_cwd']
            if payload.get('check_files') and memory.file_fingerprints(cwd, payload['check_files']) != payload['check_fingerprints']:
                raise ValueError('Acceptance files changed in saved patch')
            env, python, env_path = contracts.setup(db, job, root, stop, heartbeat)
            def run(argv, phase):
                # Relocate checker file arguments that referred to the execution tree.
                old = str(Path(job['cwd']).resolve())
                argv = [a.replace('{python}', python).replace('{workspace}', str(root)) for a in argv]
                argv = [str(cwd) + a[len(old):] if a == old or a.startswith(old + '/') else a for a in argv]
                commands.append({'phase': phase, 'argv': argv})
                spec = dict(job, kind='command', cwd=str(cwd if phase == 'acceptance' else root), timeout=payload.get('check_timeout', 60), payload=json.dumps({'argv': argv, 'environment': env}))
                logs.append(f'{phase}: ' + execute(spec, stop, heartbeat=heartbeat)[-3000:])
            for phase in ('smoke', 'regression'):
                for argv in contract.get(phase, []):
                    run(argv, phase)
            run(payload['check'], 'acceptance')
            logs.append(f'Fresh patch SHA-256: {artifact["digest"]}; changed files: {json.dumps(changed)}')
            if not contract.get('regression'):
                logs.append('Limitation: no repository regression command declared')
            verdict, category = 'accepted', 'accepted'
    except InterruptedError as exc:
        logs.append(str(exc)); category = 'verification_interrupted'
    except ExecutionError as exc:
        logs.append(str(exc))
        if commands and exc.exit_code == payload.get('check_reject_code', 1):
            verdict, category = 'rejected', 'task_result'
    except Exception as exc:
        logs.append(str(exc))
    finally:
        if env_path:
            shutil.rmtree(env_path, ignore_errors=True)
    output = memory.redact('\n'.join(logs)[-16000:])
    with db:
        db.execute('INSERT INTO verification_runs VALUES(?,?,?,?,?,?,?,?)',
                   (key, job['attempt_id'], json.dumps(commands), started, time.time(), verdict, category, output))
    evaluate(db, job['attempt_id'], verdict, 'fresh-patch-quality', key, notes=output)
    return {'category': category, 'verdict': verdict, 'output': output}

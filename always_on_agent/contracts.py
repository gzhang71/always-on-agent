"""Pinned repository setup and quality policy, with per-checkout virtualenvs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tomllib

from .workspaces import git


def pin(payload):
    root, base = payload['_source_root'], payload['_base_commit']
    names = git(root, 'ls-tree', '-r', '--name-only', base).decode().splitlines()
    raw = git(root, 'show', f'{base}:agent-contract.toml') if 'agent-contract.toml' in names else b''
    contract = tomllib.loads(raw.decode()) if raw else {}
    allowed = {'python', 'venv', 'lockfiles', 'setup', 'smoke', 'regression', 'max_changed_files', 'allowed_paths', 'allow_test_changes'}
    if set(contract) - allowed:
        raise ValueError('Unknown agent-contract.toml fields')
    for field in ('setup', 'smoke', 'regression'):
        commands = contract.get(field, [])
        if not isinstance(commands, list) or not all(isinstance(c, list) and c and all(isinstance(a, str) and a for a in c) for c in commands):
            raise ValueError(f'Contract {field} must be arrays of argv arrays')
    for field in ('lockfiles', 'allowed_paths', 'allow_test_changes'):
        if not isinstance(contract.get(field, []), list) or not all(isinstance(p, str) and p and not Path(p).is_absolute() and '..' not in Path(p).parts for p in contract.get(field, [])):
            raise ValueError(f'Invalid contract {field}')
    if type(contract.get('max_changed_files', 50)) is not int or contract.get('max_changed_files', 50) < 1:
        raise ValueError('max_changed_files must be a positive integer')
    if type(contract.get('venv', False)) is not bool or not isinstance(contract.get('python', sys.executable), str):
        raise ValueError('Invalid interpreter contract')
    locks = {name: hashlib.sha256(git(root, 'show', f'{base}:{name}')).hexdigest() for name in contract.get('lockfiles', [])}
    payload['_contract'] = contract
    payload['_contract_digest'] = hashlib.sha256(raw + json.dumps(locks, sort_keys=True).encode()).hexdigest()


def setup(db, job, root, stop, heartbeat=None):
    """Fresh venv per checkout; cache downloads by pinned lockfile/contract hash.

    Mutable site-packages are deliberately never shared with verification.
    """
    from .cli import execute
    payload = json.loads(job['payload'])
    contract = payload.get('_contract', {})
    python = shutil.which(contract.get('python', sys.executable))
    if not python:
        raise ValueError('Contract interpreter is unavailable')
    identity = execute(dict(job, kind='command', cwd=str(root), payload=json.dumps({'argv': [python, '-I', '-c', 'import sys,platform; print(sys.version); print(platform.platform())']})), stop, heartbeat=heartbeat)
    locks = {name: hashlib.sha256((Path(root) / name).read_bytes()).hexdigest() for name in contract.get('lockfiles', [])}
    cache_key = hashlib.sha256((payload.get('_contract_digest', 'default') + identity + json.dumps(locks, sort_keys=True)).encode()).hexdigest()
    cache = Path(db.execute('PRAGMA database_list').fetchone()[2]).parent / 'environment-cache' / cache_key
    cache.mkdir(parents=True, exist_ok=True)
    env = {'PIP_CACHE_DIR': str(cache.resolve()), 'PYTHONNOUSERSITE': '1'}
    def run(argv):
        spec = dict(job, kind='command', cwd=str(root), payload=json.dumps({'argv': argv, 'environment': env}))
        return execute(spec, stop, heartbeat=heartbeat)
    if contract.get('venv'):
        # Outside Git to keep generated environments out of patch artifacts.
        import tempfile
        venv = Path(tempfile.mkdtemp(prefix='venv-', dir=cache))
        try:
            run([python, '-m', 'venv', str(venv)])
        except BaseException:
            shutil.rmtree(venv, ignore_errors=True)
            raise
        python = str(venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python'))
        env['VIRTUAL_ENV'] = str(venv)
        env['PATH'] = str(Path(python).parent) + os.pathsep + os.environ.get('PATH', '')
    else:
        venv = None
    try:
        for argv in contract.get('setup', []):
            run([a.replace('{python}', python).replace('{workspace}', str(root)) for a in argv])
    except BaseException:
        if venv:
            shutil.rmtree(venv, ignore_errors=True)
        raise
    return env, python, venv

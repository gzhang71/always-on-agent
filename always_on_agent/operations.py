"""CLI operations: inspect memory, receipts, events, backups, and supervision."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time

from . import evaluation, memory


def configure(commands):
    provider = commands.add_parser('provider', help='Inspect or explicitly resume account-scoped admission')
    provider.add_argument('provider_action', choices=['status', 'resume'])
    provider.add_argument('--key', default='codex:default')
    review = commands.add_parser('review', help='Export patch and validation evidence without publishing')
    review.add_argument('id', type=int)
    review.add_argument('--output', required=True)
    commands.add_parser('status', help='Show queue health and measured heartbeat coverage')
    mem = commands.add_parser('memory', help='Manage scoped, explicitly approved lessons')
    actions = mem.add_subparsers(dest='memory_action', required=True)
    add = actions.add_parser('add')
    add.add_argument('text')
    add.add_argument('--scope', default=os.getcwd())
    add.add_argument('--evidence', required=True)
    add.add_argument('--source-attempt', type=int)
    add.add_argument('--depends', action='append', help='Relevant relative file; repeat for each dependency')
    add.add_argument('--reuse', required=True, help='Why this claim will help another task')
    add.add_argument('--days', type=float, default=30)
    for action in ('approve', 'invalidate', 'forget'):
        sub = actions.add_parser(action)
        sub.add_argument('id', type=int)
        sub.add_argument('--actor', required=True)
    refresh = actions.add_parser('revalidate')
    refresh.add_argument('id', type=int)
    refresh.add_argument('--actor', required=True)
    refresh.add_argument('--evidence', required=True)
    refresh.add_argument('--days', type=float, default=30)
    feed = actions.add_parser('feedback')
    feed.add_argument('--attempt', type=int, required=True)
    feed.add_argument('--lesson', type=int, required=True)
    feed.add_argument('--verdict', choices=['helpful','confirmed','irrelevant','misleading'], required=True)
    feed.add_argument('--actor', required=True)
    feed.add_argument('--evidence', required=True)
    actions.add_parser('report')
    actions.add_parser('list')
    search = actions.add_parser('search')
    search.add_argument('query')
    search.add_argument('--scope', default=os.getcwd())
    for name in ('events', 'usage', 'contexts', 'checks', 'memory-events', 'worker-runs', 'heartbeats', 'cycles'):
        commands.add_parser(name)
    job = commands.add_parser('job', help='Inspect or control one job')
    job.add_argument('job_action', choices=['inspect','pause','resume','cancel','retry','verify'])
    job.add_argument('id', type=int)
    job.add_argument('--acknowledge-effects', action='store_true')
    workspace = commands.add_parser('workspace', help='Inspect isolated task branches or explicitly archive/remove one')
    workspace.add_argument('workspace_action', choices=['list','archive-and-remove'])
    workspace.add_argument('--cycle', type=int)
    trial = commands.add_parser('real-trials', help='Enqueue or report predefined real repository tasks')
    trial.add_argument('trial_action', choices=['enqueue','report'])
    trial.add_argument('--manifest', required=True)
    trial.add_argument('--model')
    tracing = commands.add_parser('trace', help='Inspect structured lifecycle, memory, model and tool events')
    tracing.add_argument('--attempt', type=int)
    har = commands.add_parser('harness', help='Propose immutable configurations and evaluate them offline')
    ha = har.add_subparsers(dest='harness_action', required=True)
    ha.add_parser('list')
    propose = ha.add_parser('propose')
    propose.add_argument('--parent', type=int, default=1)
    propose.add_argument('--config', required=True, help='JSON changes: instructions, memory_limit, memory_budget only')
    propose.add_argument('--rationale', required=True)
    active = ha.add_parser('active')
    active.add_argument('--scope', default=os.getcwd())
    adoption = ha.add_parser('adopt')
    adoption.add_argument('id', type=int)
    adoption.add_argument('--scope', default=os.getcwd())
    adoption.add_argument('--actor', required=True)
    adoption.add_argument('--report', required=True)
    revert = ha.add_parser('rollback')
    revert.add_argument('id', type=int)
    revert.add_argument('--scope', default=os.getcwd())
    revert.add_argument('--actor', required=True)
    revert.add_argument('--reason', required=True)
    ha.add_parser('reflect')
    experiment = ha.add_parser('pilot')
    experiment.add_argument('--baseline', type=int, default=1)
    experiment.add_argument('--candidate', required=True, type=int)
    experiment.add_argument('--manifest', required=True)
    experiment.add_argument('--output', required=True)
    experiment.add_argument('--model')
    experiment.add_argument('--max-rollouts', '--max-calls', dest='max_calls', type=int, default=8, help='Maximum Codex executions, not internal API requests')
    experiment.add_argument('--timeout', type=float, default=90)
    experiment.add_argument('--budget-seconds', type=float, default=600)
    usage = commands.add_parser('record-cost')
    usage.add_argument('attempt', type=int)
    usage.add_argument('--usd', required=True, type=float)
    usage.add_argument('--source', required=True, help='Invoice or measured billing source; each receipt is additive')
    backup_parser = commands.add_parser('backup')
    backup_parser.add_argument('destination')
    prune = commands.add_parser('prune', help='Archive database, then remove old completed history')
    prune.add_argument('--days', required=True, type=float)
    prune.add_argument('--archive', required=True)
    service = commands.add_parser('service', help='Install, inspect, or uninstall a user launchd service')
    service.add_argument('service_action', choices=['install', 'status', 'uninstall'])
    bench = commands.add_parser('benchmark', help='Run isolated fixture tasks with predefined checks')
    bench.add_argument('--mode', choices=['baseline', 'agent'], default='baseline')
    bench.add_argument('--memory', choices=['on', 'off'], default='off')
    bench.add_argument('--model', help='Optional Codex model override for this benchmark only')
    bench.add_argument('--limit', type=int, default=12)
    bench.add_argument('--timeout', type=float, default=120)
    bench.add_argument('--output', required=True)
    compare = commands.add_parser('compare-benchmarks', help='Compare matched memory-off/on reports')
    compare.add_argument('without_memory')
    compare.add_argument('with_memory')
    soak = commands.add_parser('soak', help='Run a duration-based two-endpoint monitoring experiment')
    soak.add_argument('--output', required=True)
    soak.add_argument('--seconds', type=float, default=86400)
    soak.add_argument('--interval', type=float, default=60)
    probe = commands.add_parser('probe', help='Run bounded live operational experiments')
    probe.add_argument('--output', required=True)


def backup(db, destination):
    path = Path(destination).expanduser().resolve()
    if path.exists():
        raise ValueError('Backup destination must not exist')
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents clobbering existing backups.
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    created = os.fstat(descriptor)
    os.close(descriptor)
    target = None
    try:
        target = sqlite3.connect(path)
        db.backup(target)
    except BaseException:
        # Preserve the backup error even if closing or removing the partial file fails.
        if target is not None:
            with contextlib.suppress(BaseException):
                target.close()
        with contextlib.suppress(OSError):
            current = path.stat(follow_symlinks=False)
            if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                path.unlink()
        raise
    else:
        target.close()
    return str(path)



@contextlib.contextmanager
def exclusive(db_path):
    with open(str(Path(db_path).expanduser().resolve()) + '.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Stop the worker before maintenance') from None
        yield


def prune(db, db_path, days, archive):
    if not 0 < days < float('inf'):
        raise ValueError('Retention days must be finite and positive')
    with exclusive(db_path):
        # Lock out concurrent writers across both snapshot and deletion.
        # Backup uses another read connection while this one holds the write reservation.
        db.execute('BEGIN IMMEDIATE')
        try:
            source = sqlite3.connect(Path(db_path).expanduser().resolve())
            try:
                saved = backup(source, archive)
            finally:
                source.close()
            ids = [row[0] for row in db.execute('''SELECT a.id FROM attempts a
                JOIN outcomes o ON o.attempt_id=a.id WHERE o.finished < ?
                AND NOT EXISTS(SELECT 1 FROM lessons l WHERE l.source_attempt=a.id)
                AND NOT EXISTS(SELECT 1 FROM attempt_cycles ac JOIN cycles c ON c.id=ac.cycle_id WHERE ac.attempt_id=a.id AND c.status='active')
                AND NOT EXISTS(SELECT 1 FROM attempts newer WHERE newer.job_id=a.job_id AND newer.id>a.id AND NOT EXISTS(SELECT 1 FROM outcomes no WHERE no.attempt_id=newer.id))''',
                (time.time() - days * 86400,))]
            db.execute('CREATE TEMP TABLE purge_ids(id INTEGER PRIMARY KEY)')
            db.executemany('INSERT INTO purge_ids VALUES(?)', [(x,) for x in ids])
            db.execute('DELETE FROM checkpoints WHERE attempt_id IN (SELECT id FROM purge_ids)')
            for table in ('memory_feedback', 'verification_runs', 'usage_integrity', 'artifact_revisions', 'artifacts', 'traces', 'attempt_cycles', 'attempt_specs', 'contexts', 'checks', 'usage', 'evaluations', 'events', 'outcomes', 'attempts'):
                for op in ('UPDATE', 'DELETE'):
                    db.execute(f'DROP TRIGGER IF EXISTS immutable_{table}_{op}')
                key = 'id' if table == 'attempts' else 'attempt_id'
                db.execute(f'DELETE FROM {table} WHERE {key} IN (SELECT id FROM purge_ids)')
                for op in ('UPDATE', 'DELETE'):
                    db.execute(f"CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")
            db.execute("UPDATE jobs SET last_output=NULL,last_error=NULL WHERE updated<? AND status != 'running'",
                       (time.time() - days * 86400,))
            for op in ('UPDATE', 'DELETE'):
                db.execute(f'DROP TRIGGER IF EXISTS immutable_heartbeats_{op}')
            db.execute('DELETE FROM heartbeats WHERE observed<?', (time.time() - days * 86400,))
            for op in ('UPDATE', 'DELETE'):
                db.execute(f"CREATE TRIGGER immutable_heartbeats_{op} BEFORE {op} ON heartbeats BEGIN SELECT RAISE(ABORT, 'history is append-only'); END")
            db.execute("UPDATE cycles SET feedback=NULL WHERE status!='active' AND deadline<?", (time.time() - days * 86400,))
            db.execute('DROP TABLE purge_ids')
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return {'archive': saved, 'removed_attempts': len(ids), 'note': 'Archives retain original data; metrics now cover retained history only.'}


def service(action, db_path):
    if sys.platform != 'darwin':
        raise ValueError('Built-in service management currently supports macOS launchd')
    label = 'local.always-on-agent'
    target = f'gui/{os.getuid()}/{label}'
    path = Path.home() / 'Library/LaunchAgents' / f'{label}.plist'
    if action == 'status':
        result = subprocess.run(['launchctl', 'print', target], capture_output=True, text=True)
        return {'installed': path.exists(), 'loaded': result.returncode == 0, 'details': result.stdout or result.stderr}
    if action == 'uninstall':
        subprocess.run(['launchctl', 'bootout', target], capture_output=True)
        path.unlink(missing_ok=True)
        return {'removed': str(path)}
    if path.exists():
        raise ValueError('Service file already exists; inspect or uninstall it first')
    root = Path(__file__).resolve().parent.parent
    path.parent.mkdir(parents=True, exist_ok=True)
    # Supervised wrapper rotates logs; include current CLI location in launchd PATH.
    codex = shutil.which('codex')
    env_path = ':'.join(dict.fromkeys(([str(Path(codex).parent)] if codex else []) + os.environ.get('PATH', '/usr/bin:/bin').split(':')))
    data = {'Label': label, 'ProgramArguments': [sys.executable, '-m', 'always_on_agent.supervisor', '--db', str(Path(db_path).expanduser().resolve())],
            'WorkingDirectory': str(root), 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 5,
            'EnvironmentVariables': {'PATH': env_path, 'PYTHONUNBUFFERED': '1'}}
    with path.open('xb') as stream:
        plistlib.dump(data, stream)
    path.chmod(0o600)
    result = subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(path)], capture_output=True, text=True)
    if result.returncode:
        path.unlink(missing_ok=True)
        raise ValueError(f'launchd rejected installation: {result.stderr.strip()}')
    return {'installed': str(path), 'database': str(Path(db_path).resolve())}


def status(db):
    now = time.time()
    samples = [row[0] for row in db.execute('SELECT observed FROM heartbeats ORDER BY observed')]
    gaps = [right - left for left, right in zip(samples, samples[1:])]
    span = samples[-1] - samples[0] if samples else 0
    age = max(0, now - samples[-1]) if samples else None
    cutoff = now - 7 * 86400
    start_index = next((i for i, sample in enumerate(samples) if sample >= cutoff), len(samples))
    window_start = start_index if start_index < len(samples) and samples[start_index] == cutoff else max(0, start_index - 1)
    window = samples[window_start:]
    window_gaps = [right - left for left, right in zip(window, window[1:])]
    latest = db.execute('SELECT * FROM worker_runs ORDER BY id DESC LIMIT 1').fetchone()
    active = age is not None and age <= 90 and latest is not None and latest['stopped'] is None
    return {'queue': {row[0]: row[1] for row in db.execute('SELECT status,COUNT(*) FROM jobs GROUP BY status')},
            'providers': [dict(row) for row in db.execute('SELECT * FROM provider_state ORDER BY key')],
            'latest_worker_run': dict(latest) if latest else None,
            'lanes': {row['lane']:{'pid':row['pid'],'heartbeat_age_seconds':max(0,now-row['heartbeat']),'stopped':row['stopped']} for row in db.execute('SELECT r.* FROM worker_runs r WHERE r.id=(SELECT MAX(id) FROM worker_runs WHERE lane=r.lane)')},
            'heartbeat_samples': len(samples), 'observed_span_seconds': span,
            'largest_heartbeat_gap_seconds': max(gaps) if gaps else None,
            'latest_heartbeat_age_seconds': age, 'recent_heartbeat': active,
            'trailing_window_largest_gap_seconds': max(window_gaps) if window_gaps else None,
            'seven_day_target_met': bool(active and window and window[0] <= cutoff and window_gaps and max(window_gaps) <= 90),
            'limits': 'Heartbeat coverage is sampled every 30 seconds; gaps include sleep and downtime. It does not prove task quality or external service availability.'}


def dispatch(args, db, parser):
    try:
        if args.action == 'provider':
            from . import providers
            if args.provider_action == 'resume':
                providers.resume(db, args.key)
            result = [dict(r) for r in db.execute('SELECT * FROM provider_state ORDER BY key')]
        elif args.action == 'review':
            from .review import bundle
            result = bundle(db, args.id, args.output)
        elif args.action == 'status':
            result = status(db)
        elif args.action == 'memory':
            action = args.memory_action
            if action == 'add':
                result = memory.add(db, args.scope, args.text, args.evidence, args.source_attempt, args.days, args.depends, args.reuse)
            elif action == 'revalidate':
                result = memory.revalidate(db, args.id, args.actor, args.evidence, args.days)
            elif action == 'feedback':
                from .feedback import record
                result = record(db, args.attempt, args.lesson, args.verdict, args.actor, args.evidence)
            elif action == 'report':
                from .feedback import report
                result = report(db)
            elif action == 'list':
                result = [dict(row) for row in db.execute('SELECT * FROM lessons ORDER BY id')]
            elif action == 'search':
                result = memory.retrieve(db, args.scope, args.query)
            else:
                memory.change(db, args.id, action, args.actor)
                result = {'id': args.id, 'action': action}
        elif args.action in ('events', 'usage', 'contexts', 'checks', 'memory-events', 'worker-runs', 'heartbeats', 'cycles'):
            table = args.action.replace('-', '_')
            result = [dict(row) for row in db.execute(f'SELECT * FROM {table}')]
        elif args.action == 'job':
            from .durability import control
            if args.job_action == 'inspect':
                row = db.execute('SELECT * FROM jobs WHERE id=?',(args.id,)).fetchone()
                if row is None:
                    raise ValueError('Job does not exist')
                result = dict(row)
            else:
                result = control(db,args.id,args.job_action,args.acknowledge_effects)
        elif args.action == 'workspace':
            from .workspaces import release
            if args.workspace_action == 'list':
                result = [dict(row) for row in db.execute('SELECT * FROM workspaces ORDER BY cycle_id')]
            else:
                if args.cycle is None:
                    raise ValueError('--cycle required for archive-and-remove')
                result = release(db,args.cycle)
        elif args.action == 'real-trials':
            from .trials import enqueue_trials, report_trials
            result = enqueue_trials(db,args.manifest,args.model) if args.trial_action=='enqueue' else report_trials(db,args.manifest)
        elif args.action == 'trace':
            result = [dict(row) for row in db.execute('SELECT * FROM traces WHERE (? IS NULL OR attempt_id=?) ORDER BY id', (args.attempt, args.attempt))]
            for row in result:
                row['detail'] = json.loads(row['detail'])
        elif args.action == 'harness':
            from . import harness
            action = args.harness_action
            if action == 'list':
                result = [harness.get(db, row[0]) for row in db.execute('SELECT id FROM harnesses ORDER BY id')]
            elif action == 'propose':
                changes = json.loads(args.config)
                if not isinstance(changes, dict):
                    raise ValueError('Configuration must be a JSON object')
                result = {'candidate': harness.propose(db, args.parent, changes, args.rationale)}
            elif action == 'active':
                result = harness.get(db, harness.active(db, str(Path(args.scope).resolve())))
            elif action == 'reflect':
                result = harness.reflect(db)
            elif action == 'rollback':
                result = harness.rollback(db, args.id, str(Path(args.scope).resolve()), args.actor, args.reason)
            elif action == 'pilot':
                from .pilot import pilot
                result = pilot(db, args)
            else:
                from .pilot import adopt_report
                result = adopt_report(db, args.id, str(Path(args.scope).resolve()), args.actor, args.report)
        elif args.action == 'record-cost':
            evaluation.receipt(db, args.attempt, args.source, cost_usd=args.usd)
            result = {'recorded_usd': args.usd, 'attempt': args.attempt}
        elif args.action == 'backup':
            result = {'backup': backup(db, args.destination)}
        elif args.action == 'prune':
            result = prune(db, args.db, args.days, args.archive)
        elif args.action == 'service':
            result = service(args.service_action, args.db)
        elif args.action == 'benchmark':
            from .benchmark import benchmark
            result = benchmark(args)
        elif args.action == 'compare-benchmarks':
            from .benchmark import compare
            result = compare(args.without_memory, args.with_memory)
        elif args.action == 'soak':
            from .soak import soak
            result = soak(args.output, args.seconds, args.interval)
        elif args.action == 'probe':
            from .probes import probe
            result = probe(args.output)
        else:
            return False
        print(json.dumps(result, indent=2))
        return True
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))

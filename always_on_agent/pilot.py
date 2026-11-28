"""Offline, bounded comparisons of two harness versions on immutable task fixtures."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

from . import harness, lifecycle


def decide(cases):
    if not isinstance(cases, list) or any(not isinstance(c, dict) or c.get('split') not in ('development', 'heldout') or c.get('variant') not in ('baseline', 'candidate') or not isinstance(c.get('task'), str) or c.get('verdict') not in ('accepted', 'rejected', 'inconclusive', None) or type(c.get('reported_tokens')) is not int or c['reported_tokens'] < 0 or type(c.get('usage_known')) is not bool for c in cases):
        return {'eligible': False, 'reason': 'Malformed evaluation cases'}
    task_splits = {}
    for case in cases:
        task_splits.setdefault(case['task'], set()).add(case['split'])
    if any(len(splits) != 1 for splits in task_splits.values()):
        return {'eligible': False, 'reason': 'Malformed evaluation cases'}
    if not cases or any(case.get('verdict') == 'inconclusive' or case.get('verdict') is None and case.get('execution_status') != 'failed' for case in cases):
        return {'eligible': False, 'reason': 'Incomplete or inconclusive evaluation'}
    scores = {}
    for split in ('development', 'heldout'):
        subset = [case for case in cases if case['split'] == split]
        ids = {case['task'] for case in subset}
        if not ids or any(sum(c['task'] == ident and c['variant'] == variant for c in subset) != 1
                          for ident in ids for variant in ('baseline', 'candidate')):
            return {'eligible': False, 'reason': 'Both variants need matched development and held-out cases'}
        scores[split] = {variant: sum(c['verdict'] == 'accepted' for c in subset if c['variant'] == variant)
                         for variant in ('baseline', 'candidate')}
    no_regression = all(score['candidate'] >= score['baseline'] for score in scores.values())
    for case in cases:
        if case['variant'] == 'baseline' and case['verdict'] == 'accepted':
            match = next(c for c in cases if c['task'] == case['task'] and c['variant'] == 'candidate')
            no_regression = no_regression and match['verdict'] == 'accepted'
    improved = scores['heldout']['candidate'] > scores['heldout']['baseline']
    totals = {variant: sum(c['reported_tokens'] for c in cases if c['variant'] == variant)
              for variant in ('baseline', 'candidate')}
    covered = all(c.get('usage_known', False) for c in cases)
    heldout_tokens = {variant: sum(c['reported_tokens'] for c in cases if c['variant'] == variant and c['split'] == 'heldout') for variant in ('baseline', 'candidate')}
    efficiency = (covered and totals['baseline'] > 0 and heldout_tokens['baseline'] > 0
                  and totals['candidate'] <= .9 * totals['baseline']
                  and heldout_tokens['candidate'] <= .9 * heldout_tokens['baseline'])
    return {'eligible': bool(no_regression and (improved or efficiency)), 'scores': scores,
            'reported_tokens': totals, 'usage_coverage_complete': covered,
            'reason': 'No regression and measured quality/token improvement' if no_regression and (improved or efficiency)
                      else 'No sufficient improvement or a regression; retain baseline',
            'limits': 'One run per condition is a screening result, not statistical proof. Explicit review is required before adoption.'}



def load_manifest(path):
    raw = Path(path).read_bytes()
    if len(raw) > 1_000_000:
        raise ValueError('Manifest exceeds 1 MB')
    manifest = json.loads(raw)
    tasks = manifest.get('tasks', [])
    if not isinstance(tasks, list) or not 2 <= len(tasks) <= 16:
        raise ValueError('Manifest needs 2–16 tasks and both development/heldout splits')
    identifiers = set()
    for task in tasks:
        lessons = task.get('lessons', []) if isinstance(task, dict) else None
        if (not isinstance(task, dict) or not isinstance(task.get('id'), str) or task['id'] in identifiers
                or not task['id'].replace('-', '').replace('_', '').isalnum()
                or task.get('split') not in ('development', 'heldout')
                or not isinstance(task.get('prompt'), str) or not task['prompt'].strip()
                or not isinstance(task.get('files'), dict) or not task['files']
                or not isinstance(task.get('check'), list) or not task['check']
                or not all(isinstance(x, str) for x in task['check']) or not task['check'][0].strip()
                or not isinstance(lessons, list)
                or not all(isinstance(lesson, dict)
                           and isinstance(lesson.get('text'), str) and lesson['text'].strip()
                           and isinstance(lesson.get('evidence'), str) and lesson['evidence'].strip()
                           for lesson in lessons)):
            raise ValueError('Invalid fixture definition')
        identifiers.add(task['id'])
        for name, content in task['files'].items():
            if (not isinstance(name, str) or Path(name) == Path('.') or Path(name).is_absolute()
                    or '..' in Path(name).parts or '.git' in Path(name).parts or not isinstance(content, str)):
                raise ValueError('Fixture files must be relative, non-Git paths and string contents')
    if {task['split'] for task in tasks} != {'development', 'heldout'}:
        raise ValueError('Both development and heldout splits are required')
    return manifest, hashlib.sha256(raw).hexdigest()



def pilot(source_db, args):
    from .cli import connect, enqueue, claim, history
    manifest, manifest_digest = load_manifest(args.manifest)
    calls = len(manifest['tasks']) * 2
    if not 1 <= args.max_calls <= 32 or calls > args.max_calls:
        raise ValueError('Rollouts exceed the configured call budget (hard maximum 32)')
    if not 0 < args.timeout < float('inf') or not 0 < args.budget_seconds < float('inf'):
        raise ValueError('Timeout and total budget must be finite and positive')
    baseline, candidate = harness.get(source_db, args.baseline), harness.get(source_db, args.candidate)
    if baseline['id'] == candidate['id']:
        raise ValueError('Candidate must differ from baseline')
    root = Path(args.output).expanduser().resolve()
    if root.exists():
        raise ValueError('Pilot output directory must be new')
    root.mkdir(parents=True)
    db = connect(root / 'attempts.sqlite3')
    versions = {}
    for label, version in (('baseline', baseline), ('candidate', candidate)):
        versions[label] = harness.propose(db, 1, version['config'], 'Copied immutable pilot configuration')
    started = time.time()
    deadline = time.monotonic() + args.budget_seconds
    cases = []
    report = {'type': 'harness-pilot-v1', 'manifest_digest': manifest_digest,
              'baseline_id': baseline['id'], 'candidate_id': candidate['id'],
              'baseline_digest': baseline['digest'], 'candidate_digest': candidate['digest'],
              'engine_digest': harness.engine_digest(),
              'model': args.model, 'calls_budget': args.max_calls, 'started': started,
              'complete': False, 'cases': cases, 'eligible': False,
              'policy': 'Fixed checker, model, sandbox, task deadline and zero repairs across variants. Counterbalanced order. Adoption requires explicit review.'}
    try:
        for index, task in enumerate(manifest['tasks']):
            # Alternate order to reduce systematic first/second-run effects.
            variants = ('baseline', 'candidate') if index % 2 == 0 else ('candidate', 'baseline')
            for variant in variants:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    report['reason'] = 'Total pilot wall-time budget exhausted'
                    return report
                repo = root / task['id'] / variant
                repo.mkdir(parents=True)
                for name, content in task['files'].items():
                    file = repo / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(content)
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
                subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Harness pilot', '-c', 'user.email=pilot@localhost', 'commit', '-qm', 'Fixed fixture'], check=True)
                for lesson in task.get('lessons', []):
                    from . import memory
                    lesson_id = memory.add(db, repo, lesson['text'], lesson['evidence'], days=1)
                    memory.change(db, lesson_id, 'approve', 'pilot-fixture')
                check = [part.replace('{workspace}', str(repo)).replace('{python}', sys.executable) for part in task['check']]
                enqueue(db, 'codex', {'isolate': False, 'prompt': task['prompt'], 'model': args.model,
                        'sandbox': 'workspace-write', 'harness_id': versions[variant],
                        'check': check, 'check_timeout': 10, 'repairs': 0,
                        'task_timeout': min(args.timeout + 10, remaining), 'no_memory': not bool(task.get('lessons'))},
                        repo, timeout=min(args.timeout, remaining), retries=0, acceptance=task.get('acceptance', task['prompt']))
                job = claim(db)
                lifecycle.process(db, job, threading.Event())
                row = history(db, job['id'])[0]
                usage = db.execute('SELECT COUNT(*),COALESCE(SUM(input_tokens),0)+COALESCE(SUM(output_tokens),0) FROM usage WHERE attempt_id=?', (job['attempt_id'],)).fetchone()
                case = {'task': task['id'], 'split': task['split'], 'variant': variant,
                        'attempt': job['attempt_id'], 'execution_status': row['status'],
                        'verdict': row['verdict'], 'reported_tokens': usage[1], 'usage_known': usage[0] > 0,
                        'execution_seconds': row['finished'] - row['started']}
                cases.append(case)
                diff = subprocess.check_output(['git', '-C', str(repo), 'diff'], text=True)
                (root / f'{task["id"]}-{variant}.diff').write_text(diff)
                print(f'Pilot {task["id"]} {variant}: {row["verdict"] or row["status"]}', file=sys.stderr, flush=True)
                (root / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        report.update(decide(cases), complete=True)
        return report
    except BaseException as exc:
        report['reason'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        if report['engine_digest'] != harness.engine_digest():
            report.update(complete=False, eligible=False, reason='Runtime changed during pilot; rerun with a stable engine')
        report['finished'] = time.time()
        (root / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        db.close()


def adopt_report(db, ident, scope, actor, report_path):
    report = json.loads(Path(report_path).read_text())
    version = harness.get(db, ident)
    if (report.get('type') != 'harness-pilot-v1' or not report.get('complete')
            or report.get('candidate_digest') != version['digest']
            or report.get('engine_digest') != harness.engine_digest()
            or report.get('candidate_id') != ident or not decide(report.get('cases', []))['eligible']):
        raise ValueError('Adoption requires a complete, improving held-out pilot for this exact version')
    # A report is review evidence, not an authenticated claim; the actor must review it.
    harness.adopt(db, ident, scope, actor, f'{Path(report_path).resolve()} sha256={hashlib.sha256(Path(report_path).read_bytes()).hexdigest()}')
    return {'adopted': ident, 'scope': scope, 'actor': actor}

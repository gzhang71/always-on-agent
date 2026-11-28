"""Reproducible synthetic coding benchmark; fixture oracles are declared up front."""
import json
import logging
from pathlib import Path
import subprocess
import sys
import threading
import time

from . import memory

LOG = logging.getLogger('agent.benchmark')

# (name, broken implementation, specification, independent assertions, reference lesson)
FIXTURES = [
    ('dedupe', 'return list(set(values))', 'Deduplicate values while preserving first-occurrence order, including unhashable values.', "assert solve([3,1,3,2]) == [3,1,2]; assert solve([[1],[1],[2]]) == [[1],[2]]; assert solve([])==[]", 'Deduplicate while preserving order; list membership also supports unhashable values.'),
    ('chunks', 'return [values]', 'Split a list into chunks of size n. Reject n <= 0 with ValueError. Empty input returns [].', "assert solve([1,2,3,4,5],2)==[[1,2],[3,4],[5]]; assert solve([],2)==[]\ntry: solve([1],0)\nexcept ValueError: pass\nelse: raise AssertionError('invalid n')", 'Chunk size validation must happen before iterating, including empty inputs.'),
    ('median', 'return sorted(values)[len(values)//2]', 'Return the median without mutating input; average the middle pair for even lengths; reject empty input with ValueError.', "a=[4,1,3,2]; assert solve(a)==2.5; assert a==[4,1,3,2]; assert solve([3,1,2])==2\ntry: solve([])\nexcept ValueError: pass\nelse: raise AssertionError('empty')", 'Median needs both middle elements for even input lengths, and explicit empty-input handling.'),
    ('merge', 'return a + b', 'Merge two sorted integer lists into a sorted list, preserving duplicates and leaving inputs unchanged.', "a=[1,3,3]; b=[2,3]; assert solve(a,b)==[1,2,3,3,3]; assert a==[1,3,3] and b==[2,3]; assert solve([],[])==[]", 'Merging sorted lists must preserve duplicates and must not mutate caller inputs.'),
    ('slug', "return text.lower().replace(' ', '-')", 'Return a lowercase ASCII slug, replacing runs of non-alphanumeric ASCII characters with one hyphen and stripping edge hyphens.', "assert solve(' Hello, WORLD! ')== 'hello-world'; assert solve('a___b  c')=='a-b-c'; assert solve('!!!')==''", 'Slug separators should collapse punctuation runs and strip leading or trailing separators.'),
    ('flatten', 'return values', 'Recursively flatten nested lists; treat tuples, strings, and other non-list values as atomic.', "assert solve([1,[2,[],[3]],'ab',(4,5)])==[1,2,3,'ab',(4,5)]; assert solve([])==[]", 'Flatten only list instances; other iterables such as strings are atomic for this contract.'),
    ('counts', 'return {x:1 for x in values}', 'Return frequency counts for hashable values, supporting empty input.', "assert solve(['a','b','a'])=={'a':2,'b':1}; assert solve([])=={}; assert solve([1,1,2])=={1:2,2:1}", 'Frequency counters increment existing entries instead of overwriting them with one.'),
    ('clamp', 'return value', 'Clamp a numeric value to inclusive low/high bounds; raise ValueError if low > high.', "assert solve(-1,0,5)==0; assert solve(8,0,5)==5; assert solve(3,0,5)==3\ntry: solve(1,3,2)\nexcept ValueError: pass\nelse: raise AssertionError('bounds')", 'Validate clamp bounds before applying min/max.'),
    ('windows', 'return [values]', 'Return all contiguous list windows of width n. Reject n <= 0; n larger than input returns [].', "assert solve([1,2,3],2)==[[1,2],[2,3]]; assert solve([1],2)==[]\ntry: solve([],0)\nexcept ValueError: pass\nelse: raise AssertionError('width')", 'Sliding windows have len(values)-n+1 start positions, with explicit width validation.'),
    ('intervals', 'return values', 'Merge overlapping or touching [start,end] intervals, sorting first without mutating the input.', "a=[[5,7],[1,3],[3,6],[9,10]]; assert solve(a)==[[1,7],[9,10]]; assert a==[[5,7],[1,3],[3,6],[9,10]]; assert solve([])==[]", 'Merging intervals needs sorted copies; touching endpoints count as overlap.'),
    ('lookup', 'return fallback', 'Look up a dot-separated dictionary path; preserve falsey values; return fallback when a key is missing or traversal hits a non-dict.', "assert solve({'a':{'b':0}},'a.b',99)==0; assert solve({'a':False},'a',99) is False; assert solve({'a':1},'a.x',99)==99", 'Nested dictionary lookup should distinguish a missing key from a falsey stored value.'),
    ('retry', 'return base * attempt', 'Return exponential backoff base*2**attempt capped at cap. Reject negative attempt/base/cap; attempt must be a nonnegative integer.', "assert solve(0,2,30)==2; assert solve(4,2,10)==10\nfor args in [(-1,2,30),(1,-1,30),(1,2,-1),(1.5,2,30)]:\n try: solve(*args)\n except ValueError: pass\n else: raise AssertionError('invalid backoff')", 'Backoff should saturate at a cap without constructing huge powers for very large attempt values.'),
]
ARGS = {'chunks': 'values, n', 'merge': 'a, b', 'slug': 'text', 'clamp': 'value, low, high',
        'windows': 'values, n', 'lookup': 'data, path, fallback=None', 'retry': 'attempt, base, cap'}


def benchmark(args):
    from .cli import connect, enqueue, claim, execute, finish, check_attempt, history, metrics
    if not 1 <= args.limit <= len(FIXTURES) or not 0 < args.timeout < float('inf'):
        raise ValueError('Limit must be 1–12 and timeout finite and positive')
    root = Path(args.output).expanduser().resolve()
    if root.exists():
        raise ValueError('Benchmark output directory must not already exist')
    root.mkdir(parents=True)
    db = connect(root / 'results.sqlite3')
    started = time.time()
    results = []
    try:
        for name, broken, spec, oracle, lesson in FIXTURES[:args.limit]:
            repo = root / name
            repo.mkdir()
            (repo / 'solution.py').write_text(f'def solve({ARGS.get(name, "values")}):\n    {broken}\n')
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            subprocess.run(['git', '-C', str(repo), 'add', 'solution.py'], check=True)
            subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Agent benchmark', '-c', 'user.email=benchmark@localhost', 'commit', '-qm', 'Broken fixture'], check=True)
            if args.memory == 'on':
                ident = memory.add(db, repo, lesson, 'Synthetic fixture specification; controlled benchmark reference', days=1)
                memory.change(db, ident, 'approve', 'benchmark-fixture')
            checker = [sys.executable, '-c', f'import sys; sys.path.insert(0, {str(repo)!r}); from solution import solve\n' + oracle + '\nprint("oracle passed")']
            payload = {'isolate': False, 'sandbox': 'workspace-write', 'model': args.model, 'check': checker, 'check_timeout': 10, 'no_memory': args.memory == 'off'}
            if args.mode == 'baseline':
                payload['argv'] = [sys.executable, '-c', 'pass']
                kind = 'command'
            else:
                payload['prompt'] = f'Fix solution.py. {spec} Keep the solve signature. Work only in this repository. Do not modify other files. Validate your change.'
                kind = 'codex'
            enqueue(db, kind, payload, repo, retries=0, timeout=args.timeout, acceptance=spec)
            job = claim(db)
            try:
                output = execute(job, threading.Event(), db)
            except Exception as exc:
                finish(db, job, str(exc), '')
            else:
                finish(db, job, None, output)
                check_attempt(db, job, threading.Event())
            diff = subprocess.check_output(['git', '-C', str(repo), 'diff', '--', 'solution.py'], text=True)
            (root / f'{name}.diff').write_text(diff)
            row = history(db, job['id'])[0]
            results.append({'name': name, 'attempt_id': row['id'], 'execution_status': row['status'],
                            'verdict': row['verdict'], 'has_diff': bool(diff), 'error': row['error']})
            LOG.info('Benchmark %s: execution=%s acceptance=%s', name, row['status'], row['verdict'])
            report = {'suite': 'synthetic-python-v1', 'mode': args.mode, 'memory': args.memory,
                      'model': args.model, 'started': started, 'finished': time.time(), 'results': results, 'metrics': metrics(db),
                      'accepted_fraction_all_tasks': sum(x['verdict'] == 'accepted' for x in results) / len(results),
                      'limits': 'Small synthetic tasks, not production effectiveness. Reference hints are fixture-authored. No manual interventions or billing cost inferred.'}
            (root / 'report.json').write_text(json.dumps(report, indent=2))
        return report
    finally:
        db.close()


def compare(without_memory, with_memory):
    def read(path):
        path = Path(path).expanduser()
        return json.loads((path / 'report.json' if path.is_dir() else path).read_text())
    before, after = read(without_memory), read(with_memory)

    def validate_results(report):
        if not isinstance(report,dict):
            raise ValueError('Benchmark report must be an object')
        results = report.get('results')
        if not isinstance(results,list) or not results:
            raise ValueError('Benchmark reports must contain at least one result')
        names = []
        for result in results:
            if (not isinstance(result, dict) or not isinstance(result.get('name'),str) or not result['name'].strip()
                    or 'verdict' not in result or result['verdict'] not in ('accepted','rejected','inconclusive',None)):
                raise ValueError('Each benchmark result must contain name and verdict fields')
            if result['name'] in names:
                raise ValueError('Benchmark reports must not contain duplicate fixture names')
            names.append(result['name'])
        return names

    before_names = validate_results(before)
    after_names = validate_results(after)
    if (before['suite'] != after['suite'] or before['mode'] != 'agent' or after['mode'] != 'agent'
            or before['memory'] != 'off' or after['memory'] != 'on'
            or before.get('model') != after.get('model')
            or before_names != after_names):
        raise ValueError('Compare matched agent runs with identical suite, model, and tasks, ordered memory off then on')
    def rate(report):
        return sum(x['verdict'] == 'accepted' for x in report['results']) / len(report['results'])
    return {'suite': before['suite'], 'tasks': len(before['results']),
            'acceptance_without_memory': rate(before), 'acceptance_with_memory': rate(after),
            'acceptance_delta': rate(after) - rate(before),
            'execution_seconds_without_memory': before['metrics']['execution_seconds'],
            'execution_seconds_with_memory': after['metrics']['execution_seconds'],
            'input_tokens_without_memory': before['metrics']['input_tokens'],
            'input_tokens_with_memory': after['metrics']['input_tokens'],
            'limits': 'One run per condition with fixture-authored hints; not causal proof or production validation. Repeat with counterbalanced order and real task history.'}

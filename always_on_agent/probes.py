"""Bounded live experiments. These do not replace 24-hour or 7-day soak tests."""
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


def wait_until(predicate, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.05)
    raise TimeoutError('Probe condition did not occur')


def probe(destination):
    from .cli import connect, enqueue
    root = Path(destination).expanduser().resolve()
    if root.exists():
        raise ValueError('Probe output directory must not exist')
    root.mkdir(parents=True)
    path = root / 'results.sqlite3'
    db = connect(path)
    base = [sys.executable, '-m', 'always_on_agent', '--db', str(path), 'run', '--poll', '.05']
    workers = []
    report = {'crash_restarts': [], 'http_transitions': [], 'shutdown': None,
              'limits': 'Bounded local probes only; not a 24-hour monitor or 7-day uptime measurement.'}
    healthy = [True, True]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            index = 1 if self.path == '/two' else 0
            self.send_response(200 if healthy[index] else 503)
            self.end_headers()
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def start():
        p = subprocess.Popen(base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        workers.append(p)
        return p

    def stopped(p, hard=False):
        if p.poll() is None:
            p.kill() if hard else p.terminate()
        p.wait(timeout=5)

    def completed(ident):
        return db.execute("SELECT status FROM jobs WHERE id=?", (ident,)).fetchone()[0] in ('succeeded','completed_unverified')

    def alive(pid):
        result = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True)
        return result.returncode == 0 and not result.stdout.strip().startswith('Z')

    try:
        for index in range(3):
            marker = root / f'child-{index}.pid'
            script = f'import os,time; from pathlib import Path; Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)'
            ident = enqueue(db, 'command', {'retry_policy': 'safe', 'argv': [sys.executable, '-c', script]}, root, timeout=120, retries=0)
            worker = start()
            wait_until(marker.exists)
            pid = int(marker.read_text())
            stopped(worker, hard=True)
            wait_until(lambda: not alive(pid), timeout=5)
            # Replace the pending work with a harmless completion after recording interruption.
            # A real retry runs the original payload; this fixture uses a one-shot marker.
            with db:
                db.execute('UPDATE jobs SET payload=? WHERE id=?', (json.dumps({'retry_policy':'safe','argv': [sys.executable, '-c', 'pass']}), ident))
            began = time.monotonic()
            worker = start()
            wait_until(lambda: completed(ident))
            latency = time.monotonic() - began
            stopped(worker)
            report['crash_restarts'].append({'job_id': ident, 'restart_seconds': latency, 'child_stopped': not alive(pid)})
        ids = [enqueue(db, 'http', {'url': f'http://127.0.0.1:{server.server_port}/{suffix}'}, root,
                       interval=.1, timeout=1, retries=0) for suffix in ('one', 'two')]
        worker = start()
        for cycle in range(3):
            index = cycle % 2
            healthy[index] = False
            began = time.monotonic()
            before = db.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
            def has(kind):
                return db.execute('SELECT 1 FROM events WHERE id>? AND job_id=? AND kind=?', (before, ids[index], kind)).fetchone() is not None
            wait_until(lambda: has('failure'))
            latency = time.monotonic() - began
            healthy[index] = True
            wait_until(lambda: has('recovery'))
            report['http_transitions'].append({'endpoint': index, 'detection_seconds': latency, 'recovered': True})
        stopped(worker)
        # SIGTERM during a parent + SIGTERM-resistant child, with a queued job untouched.
        marker = root / 'grandchild.pid'
        child = f'import os,signal,time; from pathlib import Path; signal.signal(signal.SIGTERM, signal.SIG_IGN); Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)'
        parent = f'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",{child!r}]); time.sleep(60)'
        ident = enqueue(db, 'command', {'argv': [sys.executable, '-c', parent]}, root, timeout=120)
        untouched = enqueue(db, 'command', {'argv': [sys.executable, '-c', 'pass']}, root, delay=3600)
        worker = start()
        wait_until(marker.exists)
        pid = int(marker.read_text())
        stopped(worker)
        wait_until(lambda: not alive(pid), timeout=5)
        pending = db.execute('SELECT status FROM jobs WHERE id=?', (untouched,)).fetchone()[0]
        report['shutdown'] = {'child_stopped': not alive(pid), 'queued_job_status': pending, 'job_id': ident}
        report['passed'] = (all(x['restart_seconds'] < 60 and x['child_stopped'] for x in report['crash_restarts'])
                            and len(report['http_transitions']) == 3 and pending == 'pending')
        return report
    except BaseException as exc:
        report['passed'] = False
        report['error'] = str(exc)
        raise
    finally:
        for worker in workers:
            with contextlib.suppress(Exception):
                stopped(worker)
        server.shutdown()
        server.server_close()
        db.close()
        (root / 'report.json').write_text(json.dumps(report, indent=2))

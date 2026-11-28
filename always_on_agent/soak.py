"""Duration-based, local two-endpoint monitoring experiment."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


def soak(destination, seconds=86400, interval=60):
    from .cli import connect, enqueue
    if not 0 < interval < float('inf') or not 12 * interval <= seconds < float('inf'):
        raise ValueError('Duration must be finite and at least 12 check intervals')
    root = Path(destination).expanduser().resolve()
    if root.exists():
        raise ValueError('Soak output directory must not already exist')
    root.mkdir(parents=True)
    path = root / 'results.sqlite3'
    db = connect(path)
    states = [True, True]
    stop = threading.Event()
    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.signal(sig, lambda *_: stop.set())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if states[self.path == '/two'] else 503)
            self.end_headers()
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    jobs = [enqueue(db, 'http', {'url': f'http://127.0.0.1:{server.server_port}/{name}'}, root,
                    interval=interval, timeout=min(interval, 5), retries=0) for name in ('one', 'two')]
    worker = subprocess.Popen([sys.executable, '-m', 'always_on_agent', '--db', str(path),
                               'run', '--poll', str(min(interval / 4, 1))],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started = time.time()
    began = time.monotonic()
    injections = []
    report = {}
    try:
        while not stop.is_set():
            elapsed = time.monotonic() - began
            if worker.poll() is not None:
                raise RuntimeError('Monitoring worker exited unexpectedly')
            states[:] = [True, True]
            for cycle, fraction in enumerate((.15, .45, .75)):
                offset = seconds * fraction
                if elapsed >= offset and len(injections) <= cycle:
                    injections.append({'endpoint': cycle % 2, 'started': time.time()})
                if offset <= elapsed < offset + 2 * interval:
                    states[cycle % 2] = False
            events = [dict(row) for row in db.execute('SELECT * FROM events ORDER BY id')]
            complete = elapsed >= seconds
            checks = db.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0]
            report = {'started': started, 'updated': time.time(), 'elapsed_seconds': elapsed,
                      'target_seconds': seconds, 'complete': complete, 'check_count': checks,
                      'outages': injections, 'events': events,
                      'passed': complete and len(injections) == 3 and all(
                          any(e['job_id'] == jobs[x['endpoint']] and e['kind'] == 'failure' and x['started'] <= e['created'] <= x['started'] + 2 * interval + 2 for e in events)
                          and any(e['job_id'] == jobs[x['endpoint']] and e['kind'] == 'recovery' and e['created'] > x['started'] for e in events)
                          for x in injections),
                      'limits': 'Controlled localhost endpoints. Does not measure external network availability or laptop sleep uptime.'}
            temporary = root / 'report.tmp'
            temporary.write_text(json.dumps(report, indent=2) + '\n')
            temporary.replace(root / 'report.json')
            if complete:
                break
            stop.wait(min(interval / 4, 1))
        return report
    finally:
        worker.terminate()
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()
        server.shutdown()
        server.server_close()
        db.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)

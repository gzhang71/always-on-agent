"""Contain a command's process group and stop it when its worker pipe closes."""
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

from capture import HeadTail, Receipts


def main():
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    def watch_parent():
        try:
            # The worker owns the write end and never sends input.
            while os.read(0, 1):
                pass
        finally:
            stop.set()

    threading.Thread(target=watch_parent, daemon=True).start()
    environment = dict(os.environ)
    receipt_path = environment.pop('ALWAYS_ON_AGENT_USAGE_PATH', None)
    receipts = Receipts(receipt_path) if receipt_path else None
    log = HeadTail()
    try:
        process = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True, env=environment)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        if receipts:
            receipts.close()
        return 127

    def copy_output():
        try:
            while data := process.stdout.read(8192):
                log.feed(data)
                if receipts:
                    receipts.feed(data)
        finally:
            if receipts:
                receipts.close()
            try:
                log.write(sys.stdout.buffer)
            except BrokenPipeError:
                stop.set()

    copier = threading.Thread(target=copy_output, daemon=True)
    copier.start()
    try:
        while process.poll() is None and not stop.wait(0.05):
            pass
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        deadline = time.monotonic() + .3
        while time.monotonic() < deadline:
            process.poll()
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(.02)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        copier.join(timeout=2)
    return process.returncode if process.returncode >= 0 else 128 - process.returncode


if __name__ == '__main__':
    sys.exit(main())

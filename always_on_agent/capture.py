"""Bounded diagnostic output and a separate bounded usage-receipt channel."""
from collections import deque
import json
import os


class HeadTail:
    def __init__(self, head_limit=1024 * 1024, tail_limit=7 * 1024 * 1024):
        self.head_limit, self.tail_limit = head_limit, tail_limit
        self.head = bytearray()
        self.tail = deque()
        self.tail_bytes = self.total = 0

    def feed(self, data):
        self.total += len(data)
        take = min(len(data), self.head_limit - len(self.head))
        self.head.extend(data[:take])
        data = data[take:]
        if data:
            self.tail.append(data)
            self.tail_bytes += len(data)
        while self.tail_bytes > self.tail_limit:
            excess = self.tail_bytes - self.tail_limit
            first = self.tail.popleft()
            if len(first) > excess:
                self.tail.appendleft(first[excess:])
                self.tail_bytes -= excess
            else:
                self.tail_bytes -= len(first)

    def write(self, stream):
        stream.write(self.head)
        dropped = self.total - len(self.head) - self.tail_bytes
        if dropped:
            stream.write(b'\n' + json.dumps({'type':'agent.output_truncated','dropped_bytes':dropped}).encode() + b'\n')
        for part in self.tail:
            stream.write(part)
        stream.flush()


class Receipts:
    def __init__(self, path, limit=1024 * 1024):
        self.stream = open(path, 'xb')
        os.chmod(path, 0o600)
        self.limit, self.written = limit, 0
        self.buffer = bytearray()
        self.skipping = self.incomplete = False

    def feed(self, chunk):
        for segment in chunk.splitlines(keepends=True):
            end = segment.endswith(b'\n')
            if not self.skipping:
                if len(self.buffer) + len(segment) > 1024 * 1024:
                    self.buffer.clear()
                    self.skipping = self.incomplete = True
                else:
                    self.buffer.extend(segment)
            if end:
                if not self.skipping:
                    self.line(bytes(self.buffer))
                self.buffer.clear()
                self.skipping = False

    def line(self, line):
        if not line.lstrip().startswith(b'{'):
            return
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            return
        if isinstance(event, dict) and event.get('type') == 'turn.completed':
            encoded = json.dumps(event).encode() + b'\n'
            if self.written + len(encoded) <= self.limit - 256:
                self.stream.write(encoded)
                self.written += len(encoded)
            else:
                self.incomplete = True

    def close(self):
        if self.buffer and not self.skipping:
            self.line(bytes(self.buffer))
        self.stream.write(json.dumps({'type':'agent.usage_complete','complete':not self.incomplete}).encode()+b'\n')
        self.stream.close()

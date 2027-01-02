"""Loopback S3 subset with concurrent requests and a shared, weighted link."""
from collections import Counter
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
import time


class Link:
    """Fluid processor sharing. One virtual byte costs sum(weights) real bytes."""
    def __init__(self, mib):
        self.rate = mib * 2**20
        self.changed = threading.Condition()
        self.expired = threading.Event()
        self.now = time.monotonic()
        self.position = 0
        self.shared_bytes = 0
        self.active = []

    def advance(self, now):
        budget = (now - self.now) * self.rate
        self.now = now
        while self.active:
            end = min(self.active)[0]
            weight = sum(w for _, w in self.active)
            cost = (end - self.position) * weight
            if len(self.active) > 1:
                self.shared_bytes += min(cost, budget)
            if budget < cost:
                self.position += budget / weight
                break
            self.position = end
            budget -= cost
            self.active = [(e, w) for e, w in self.active if e > end]

    def cancel(self):
        with self.changed:
            self.expired.set()
            self.changed.notify_all()

    def transfer(self, size, weight):
        if not size or not self.rate:
            return
        with self.changed:
            self.advance(time.monotonic())
            end = self.position + size / weight
            self.active.append((end, weight))
            self.changed.notify_all()
            while self.position < end and not self.expired.is_set():
                delay = (end - self.position) * sum(w for _, w in self.active) / self.rate
                self.changed.wait(min(delay, 60))
                self.advance(time.monotonic())
                if self.position >= end:
                    self.changed.notify_all()


class Store(ThreadingHTTPServer):
    daemon_threads = False  # server_close joins even abandoned PUTs

    def __init__(self, port, seed, ms, jitter, mib, priority=1):
        self.lock = threading.Lock()
        self.seed, self.ms, self.jitter = seed, ms, jitter
        self.link = Link(mib)
        self.priority = priority
        self.objects = {}
        self.head = {}
        self.stats = Counter()
        self.attempts = Counter()
        self.errors = []
        super().__init__(('127.0.0.1', port), Request)

    def handle_error(self, request, address):
        self.errors.append(address)
        super().handle_error(request, address)

    def delay(self, op, path):
        # Slot order is stable even if the publishers swap places. Separate
        # reads of published slots from the writer's read-back.
        with self.lock:
            last = self.head.get('last', 0)
            if path.startswith('/slots/'):
                slot = int(path.split('/')[2].split('-')[0])
                key = (op, f'/slots/{slot}', slot <= last)
            elif path.startswith('/packs/'):
                boundary = re.sub(r'-[0-9]+\.', '.', path)
                key = (op, boundary, False)
            elif path == '/r3-head.json':
                key = (op, path, last)
            else:
                key = (op, path, False)
            self.attempts[key] += 1
            token = f'{self.seed}/{key}/{self.attempts[key]}'
            u = int.from_bytes(hashlib.sha256(token.encode()).digest()[:8], 'big') / 2**64
            delay = self.ms + self.jitter * (2*u-1)
            self.stats['requests'] += 1
            self.stats['delay_ms'] += delay
        return delay / 1000

    def snapshot(self):
        with self.lock, self.link.changed:
            self.link.advance(time.monotonic())
            stats = self.stats.copy()
            stats['shared_bytes'] = round(self.link.shared_bytes)
            return self.head, stats, tuple(self.objects)

    def apply(self, op, path, headers, body):
        # Caller holds lock. Compare at application time, even on disconnect.
        data, tag = self.objects.get(path, (None, None))
        stats = self.stats
        if op == 'PUT':
            stats['upload'] += len(body)
            valid = (headers.get('If-None-Match') == '*' if tag is None
                     else headers.get('If-Match') == tag)
            if not valid:
                stats['preconditions'] += 1
                if path == '/r3-head.json':
                    stats['races'] += 1
                return 412, b'', None
            if path == '/r3-head.json':
                self.head = json.loads(json.loads(body)['data'])
                stats['swaps'] += 1
            self.objects[path] = body, '"' + hashlib.sha256(body).hexdigest() + '"'
            return 200, b'', None
        if op == 'DELETE':
            if self.objects.pop(path, None):
                stats['deleted'] += 1
            return 204, b'', None
        if data is None:
            return 404, b'', None
        span = headers.get('Range')
        if span:
            match = re.fullmatch(r'bytes=(\d+)-(\d+)', span)
            if not match:
                return 416, b'', None
            start, end = map(int, match.groups())
            data = data[start:end+1]
            if not data:
                return 416, b'', None
            stats['range'] += len(data)
        stats['download'] += len(data)
        return 206 if span else 200, data, tag


class Request(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            with self.server.lock:
                self.server.stats['disconnects'] += 1

    def execute(self):
        store = self.server
        path = self.path
        size = int(self.headers['Content-Length']) if self.command == 'PUT' else 0
        body = self.rfile.read(size)
        if len(body) != size:
            return
        half = store.delay(self.command, path) / 2
        weight = 1 if path.startswith('/packs/') else store.priority
        if half and store.link.expired.wait(half):
            return
        store.link.transfer(size, weight)
        with store.lock:
            if store.link.expired.is_set():
                return
            status, data, tag = store.apply(self.command, path, self.headers, body)
        store.link.transfer(len(data), weight)
        if half and store.link.expired.wait(half):
            return
        self.send_response(status)
        if tag:
            self.send_header('ETag', tag)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    do_GET = do_PUT = do_DELETE = execute


@contextmanager
def serve(*args, grace=5):
    server = Store(*args)
    try:
        thread = threading.Thread(target=server.serve_forever, args=(.02,))
        thread.start()
        yield server
    finally:
        server.shutdown()
        thread.join()
        # Let abandoned writes linearize normally. A stalled simulated link
        # invalidates the run instead of holding the next trial indefinitely.
        timer = threading.Timer(grace, server.link.cancel)
        timer.start()
        try:
            server.server_close()
        finally:
            timer.cancel()
            timer.join()
    if server.link.expired.is_set():
        raise TimeoutError('S3 requests still pending at shutdown')
    assert not server.errors, server.errors

"""Opt-in loopback benchmark. Requires a release server."""
import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from r3_test import rpc, PORT, BLOODSTREAM, HERE

ports = range(PORT + 6, PORT + 9)
group = ','.join(map(str, ports))
url = f'http://127.0.0.1:{PORT+9}'
objects = {}
size = 0
width = 13
length = 65536


def store(key, data):
    global size
    size += len(data) - len(objects.get(key, b''))
    if size > 96 * 2**20:
        raise MemoryError('object budget')
    objects[key] = data


class Bucket(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = objects.get(self.path)
        if data is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('ETag', f'"{hashlib.sha256(data).hexdigest()}"')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        old = objects.get(self.path)
        valid = (self.headers.get('If-None-Match') == '*' if old is None else
                 self.headers.get('If-Match') == f'"{hashlib.sha256(old).hexdigest()}"')
        if valid:
            store(self.path, data)
        self.send_response(200 if valid else 412)
        self.send_header('Content-Length', '0')
        self.end_headers()


def batch(start, count):
    return [dict(subject=f'bench.{i%17}', payload=f'{i:016d}'.ljust(length, 'x'))
            for i in range(start, start + count)]


def wait(proc):
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    return round(usage.ru_maxrss / (2**20 if sys.platform == 'darwin' else 1024), 2)


def report(label, started, *args):
    print(label, round(time.monotonic()-started, 2), 's', *args, 'free GiB',
          round(shutil.disk_usage(HERE).free/2**30, 2), flush=True)


def request(port, op, **fields):
    # A missing reply can hide a chosen group. Retry the identical compare
    # and append. There is only one writer and we verify all contents later.
    for attempt in range(90):
        try:
            reply = rpc(port, op, **fields)
            if reply['status'] != 'unavailable':
                if reply['status'] == 'conflict':
                    assert attempt > 0
                    assert op == 'commit' and reply['actual'] == fields['expected']+width
                    print('resolved unknown at', reply['head'], flush=True)
                return reply
        except (OSError, struct.error):
            pass
        if not attempt:
            print('retry', op, fields.get('expected', fields.get('start')), flush=True)
        time.sleep(.1)
        port = ports[attempt % 3]
    raise TimeoutError(op)


def run(root, writes):
    head = 0
    for generation in range(2):
        start = time.monotonic()
        op = 'restore-s3' if head else 'init-s3'
        proc = subprocess.Popen([BLOODSTREAM, op, root, group, url])
        peak = wait(proc)
        report(op, start, 'peak MiB', peak)
        assert proc.returncode == 0 and peak <= 64
        nodes = []
        start = time.monotonic()
        try:
            for p in ports:
                nodes.append(subprocess.Popen([BLOODSTREAM, 'r3', root/str(p), str(p), group, url]))
            while True:
                assert all(n.poll() is None for n in nodes)
                assert time.monotonic()-start < 3600
                try:
                    statuses = [rpc(p, 'status') for p in ports]
                    leaders = [p for p, r in zip(ports, statuses) if r['status']=='leader']
                    if len(leaders)==1 and all(r['head']==head for r in statuses):
                        break
                except OSError:
                    pass
                time.sleep(.1)
            p = leaders[0]
            report('boot', start, head)
            start = time.monotonic()
            for _ in range(1 if generation else writes):
                reply = request(p, 'commit', filter='bench.>', expected=head, batch=batch(head+1, width))
                assert reply['status'] in ('ok','conflict') and reply['head']==head+width, reply
                head += width
                if head % (500*width) == 0:
                    report('committed', start, head*length, size)
                    assert shutil.disk_usage(HERE).free > 2**30
            report('writes', start, 'logical', head*length, 'stored', size,
                   'ratio', round(head*length/size, 1))
            start = time.monotonic()
            cursor = 1 if generation else max(1, head-15)
            first = cursor
            while cursor <= head:
                resp = request(p, 'replay', start=cursor)
                rows = resp['records']
                assert resp['status']=='ok' and resp['head']==head and rows
                for row, item in zip(rows, batch(cursor, len(rows))):
                    assert row == dict(sequence=cursor, **item), cursor
                    cursor += 1
                if cursor % 10000 < len(rows):
                    report('replayed', start, cursor-1)
            assert cursor == head+1
            report('replay', start, 'verified', cursor-first, 'records')
        finally:
            for node in nodes:
                if node.returncode is None:
                    os.kill(node.pid, 9)
            peaks = [wait(n) for n in nodes if n.returncode is None]
            print('node peaks MiB', peaks, flush=True)
        assert len(peaks) == 3 and max(peaks) <= 64
        for p in ports:
            shutil.rmtree(root/str(p))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--writes', type=int, default=10)
    args = parser.parse_args()
    if not __debug__ or args.writes < 1:
        parser.error('enable assertions and specify a positive write count')
    with HTTPServer(('127.0.0.1', PORT+9), Bucket) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            run(Path(tmp), args.writes)

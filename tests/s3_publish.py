"""Opt-in counterbalanced loopback trials. Pass two release server paths."""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer
import json
import math
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time

import s3_online as online
from s3_online import s
from split_test import recv


class Storage(online.Storage):
    def send_response(self, code, message=None):
        if self.command == 'PUT' and self.key() == '_r3-head.json':
            if code == 412:
                s.stats['races'] += 1
            if code == 200:
                s.stats['swaps'] += 1
        super().send_response(code, message)


def publish_batches(leader, batches, snapshot, acknowledged=None):
    gate = threading.Barrier(len(batches)+1)

    width = len(batches[0][0])

    def publish(items):
        times = []
        port = leader
        failures = collections.Counter()
        expected = 0
        gate.wait()
        for batch in items:
            body = s.encode(dict(v=1, op='commit', filter=batch[0]['subject'],
                                 expected=expected, batch=batch))
            frame = struct.pack('!I', len(body)) + body
            start = time.monotonic()
            # No other writer uses this subject. A higher revision
            # on retry resolves an uncertain commit without duplication.
            retries = 0
            for attempt in range(1000 if acknowledged else 10):
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=3) as sock:
                        sock.sendall(frame)
                        reply = recv(sock)
                    status = reply['status']
                except (OSError, struct.error, ValueError):
                    status = 'unknown'
                if status == 'ok':
                    expected = reply['head']
                    break
                if attempt and status == 'conflict' and reply['actual'] > expected:
                    expected = reply['actual']
                    failures['resolved'] += 1
                    break
                failures[status] += 1
                if acknowledged and status == 'backpressure':
                    time.sleep(.005)
                    continue
                retries += 1
                if retries >= 10 or status not in ('unknown', 'unavailable'):
                    raise RuntimeError((status, failures))
                port = online.leader()
            else:
                raise RuntimeError(failures)
            now = time.monotonic()
            if acknowledged:
                acknowledged(expected//width, now)
            times.append((expected//width, (now-start)*1000))
        return times, failures

    with ThreadPoolExecutor(len(batches)) as pool:
        jobs = [pool.submit(publish, items) for items in batches]
        start = time.monotonic()
        gate.wait()
        results = [job.result() for job in jobs]
        end = time.monotonic()
        state = snapshot()
    errors = sum((counts for _, counts in results), collections.Counter())
    ordered = sorted(row for sample, _ in results for row in sample)
    count = len(ordered)
    assert [slot for slot, _ in ordered] == list(range(1, count+1))
    times = sorted(t for _, t in ordered)
    return state, start, end, ordered, times, errors


def measure(binary, enabled, batches):
    s.tags.clear()
    s.sizes.clear()
    s.stats.clear()
    online.head = {}
    online.overlap.clear()
    online.active = False
    mode = 'r3-compact' if enabled else 'r3'
    subprocess.run([binary, 'init-s3', s.root, s.group, s.url], check=True,
                   stdout=subprocess.DEVNULL)
    peaks = []
    try:
        for port in s.ports:
            online.nodes[port] = subprocess.Popen(
                [binary, mode, s.root/str(port), str(port), s.group, s.url],
                stdout=subprocess.DEVNULL)
        leader = online.leader(0)
        s.stats.clear()
        (head, stats), start, end, ordered, times, errors = publish_batches(
            leader, batches, lambda: (online.head, s.stats.copy()))
        count = len(ordered)
        width = len(batches[0][0])
        assert head['last'] == count, (head, count, errors)
        while enabled and (online.head['cleaning'] or count-online.head['packed'] > 64):
            assert time.monotonic()-end < 60
            time.sleep(.005)
        drain = time.monotonic()-end
        loose = sum(k.startswith('_slots_') for k in s.tags)
        assert loose == count-online.head['packed']
        if enabled:
            assert head['packed'] and loose <= 64
    finally:
        for port in list(online.nodes):
            proc = online.nodes.pop(port)
            proc.kill()
            peaks.append(s.wait(proc))
    assert max(peaks) < 64, peaks
    return dict(binary=str(binary), mode=mode, clients=len(batches), errors=dict(errors),
                latency=[round(times[math.ceil(q*count)-1], 3) for q in (.5,.95,.99)],
                rate=round(count/(end-start), 2), rss=peaks, leader=leader-s.ports[0],
                packed=head['packed'], deleted=stats['delete'], backlog=count-head['packed'],
                drain_ms=round(drain*1000) if enabled else None, loose=loose,
                races=stats['races'], extra=stats['swaps']-count, width=width,
                elapsed=end-start, through_drain=count/(end-start+drain),
                overlap=sorted(online.overlap), samples=[t for _, t in ordered])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--writes', type=int, default=320)
    parser.add_argument('--width', type=int, choices=[5, 13], default=5)
    parser.add_argument('--clients', type=int, default=1)
    parser.add_argument('--rounds', type=int, default=4)
    args = parser.parse_args()
    if not __debug__ or args.rounds < 1 or args.clients < 1 or args.writes < 128 or args.writes % args.clients:
        parser.error('enable assertions and use at least 128 writes divisible by clients')
    batches = [[] for _ in range(args.clients)]
    for i in range(args.writes):
        client = i % args.clients
        batches[client].append([dict(s.noise(i*args.width+j), subject=s.name(client)) for j in range(args.width)])
    cases = [(binary, enabled) for binary in (args.base, args.candidate)
             for enabled in (False, True)]
    with HTTPServer(('127.0.0.1', s.ports[-1]+1), Storage) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for r in range(args.rounds):
            for i in (0, 1, 3, 2):
                with tempfile.TemporaryDirectory(dir=s.HERE/'.context') as tmp:
                    s.root, s.bucket = Path(tmp)/'cluster', Path(tmp)/'bucket'
                    s.root.mkdir()
                    s.bucket.mkdir()
                    result = measure(*cases[(i+r)%4], batches)
                    print(json.dumps(result), flush=True)
        server.shutdown()

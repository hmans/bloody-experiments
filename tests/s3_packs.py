"""Opt-in packed storage trials. Run with a release build, on loopback only."""
import argparse
import collections
import contextlib
import functools
import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from s3_scale import ports, group, url, wait, report, request, rpc, BLOODSTREAM, HERE

stats = collections.Counter()
tags = {}
sizes = {}
width = 13
length = 65536
subjects = 8192
repeat = 8


def store(key, data):
    (bucket/key).write_bytes(data)
    tags[key] = f'"{hashlib.sha256(data).hexdigest()}"'
    sizes[key] = len(data)


class Storage(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def key(self):
        # Flat keys only.
        return '_' + self.path.lstrip('/').replace('/', '_')

    def do_GET(self):
        key = self.key()
        if key not in tags:
            self.send_error(404)
            return
        span = self.headers.get('Range')
        with (bucket/key).open('rb') as f:
            if span:
                start, end = map(int, span.removeprefix('bytes=').split('-'))
                f.seek(start)
                data = f.read(end-start+1)
            else:
                data = f.read()
        stats['range' if span else 'get'] += 1
        stats['read'] += len(data)
        self.send_response(206 if span else 200)
        self.send_header('ETag', tags[key])
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        key = self.key()
        data = self.rfile.read(int(self.headers['Content-Length']))
        stats['put'] += 1
        stats['sent'] += len(data)
        valid = (self.headers.get('If-None-Match') == '*' if key not in tags
                 else self.headers.get('If-Match') == tags[key])
        if valid:
            store(key, data)
        self.send_response(200 if valid else 412)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_DELETE(self):
        key = self.key()
        stats['delete'] += 1
        (bucket/key).unlink()
        del tags[key], sizes[key]
        self.send_response(204)
        self.end_headers()


def phase(label, start, *args):
    report(label, start, *args, 'objects', len(tags), 'bytes', sum(sizes.values()), dict(stats))
    stats.clear()


def encode(obj):
    return json.dumps(obj, separators=(',', ':')).encode()


# For fixed suffix length, appending equal bytes to two CRC states
# transforms their XOR linearly. Tabulate the four bytes independently.
def combine(crc, n):
    zero = bytes(n)
    base = crc(zero)
    bits = [crc(zero, 1 << i) ^ base for i in range(32)]
    table = []
    for shift in range(0, 32, 8):
        row = [0]
        for bit in bits[shift:shift+8]:
            row += [value ^ bit for value in row]
        table.append(row)

    def join(prefix, suffix):
        value = crc(prefix)
        for row in table:
            suffix ^= row[value & 255]
            value >>= 8
        return suffix
    return join


def name(i):
    return f'bench.{i:04d}'


def fixture_write(i, j):
    return dict(subject=name(i), payload=f'{i:04d}/{j:02d}'.ljust(length, 'x'))


def fixture(segments):
    from google_crc32c import value, extend
    start = time.monotonic()

    @functools.cache
    def suffix(i):
        raw = encode([fixture_write(i, j) for j in range(width)])
        return len(raw), value(raw), zlib.crc32(raw), zlib.compress(raw, 6, wbits=-15)

    size = suffix(0)[0]
    frame_crc = combine(lambda b, c=0: extend(c, b), size)
    gzip_crc = combine(zlib.crc32, size)
    check = directory = slot = 0
    for _ in range(segments):
        data = bytearray()
        entries = bytearray()
        names = {}
        prev = check
        for local in range(1024):
            i = slot // repeat % subjects
            slot += 1
            names[name(i)] = (1023-local)*width
            n, castagnoli, ieee, compressed = suffix(i)
            assert n == size
            header = struct.pack('<QQ', slot, 8) + b'r3.batch'
            prefix = struct.pack('<IQI', check, n+len(header), frame_crc(header, castagnoli)) + header
            # A non-final stored DEFLATE block followed by the cached final blocks.
            member = (bytes.fromhex('1f8b08000000000000ff00') +
                      struct.pack('<HH', len(prefix), 65535-len(prefix)) + prefix + compressed +
                      struct.pack('<II', gzip_crc(prefix, ieee), len(prefix)+n))
            check = value(member)
            entries += struct.pack('<III', len(member), width, check)
            data += member
        body = value(bytes(data))
        meta = struct.pack('<QIIII', slot, directory, prev, body, 1024) + entries
        for subject, after in names.items():
            meta += struct.pack('<II', after, len(subject)) + subject.encode()
        directory = value(meta)
        store(f'_packs_{slot}-{body}.seg', data)
        store(f'_packs_{slot}-{directory}.idx', meta)
    head = encode(dict(version=3, group=group, epoch='fixture', last=slot, checksum=check,
                       packed=slot, directory=directory))
    store('_r3-head.json', encode(dict(data=head.decode(), checksum=value(head))))
    phase('generated', start, slot, 'slots', slot*width*length, 'payload bytes')
    return slot*width


def command(op):
    start = time.monotonic()
    proc = subprocess.Popen([BLOODSTREAM, op, root, group, url])
    peak = wait(proc)
    if op=='restore-s3':
        assert stats['range']==0 and stats['get']==1+sum(k.endswith('.idx') or k.startswith('_slots_') for k in tags)
    phase(op, start, 'peak MiB', peak)
    assert proc.returncode == 0 and peak < 64


@contextlib.contextmanager
def cluster(head):
    nodes = []
    start = time.monotonic()
    try:
        for p in ports:
            nodes.append(subprocess.Popen([BLOODSTREAM, 'r3', root/str(p), str(p), group, url],
                                          stdout=subprocess.DEVNULL))
        while True:
            assert all(n.poll() is None for n in nodes)
            assert time.monotonic()-start < 600
            try:
                status = [rpc(p, 'status') for p in ports]
                leaders = [p for p, r in zip(ports, status) if r['status']=='leader']
                if len(leaders)==1 and all(r['head']==head for r in status):
                    break
            except OSError:
                pass
            time.sleep(.1)
        phase('boot', start, head, 'index bytes per node',
              sum(f.stat().st_size for f in (root/str(p)).glob('*.idx')))
        yield leaders[0]
    finally:
        for node in nodes:
            if node.returncode is None:
                os.kill(node.pid, 9)
        peaks = [wait(n) for n in nodes if n.returncode is None]
        print('node peaks MiB', peaks, flush=True)
    assert len(peaks)==3 and max(peaks)<64


def samples(segments):
    head = fixture(segments)
    command('restore-s3')
    subject = name(0)
    cycle = subjects*repeat*width
    expected = ((head-1)//cycle)*cycle + repeat*width
    item = dict(subject=subject, payload='append')
    with cluster(head) as p:
        start = time.monotonic()
        positions = {1, head, head-width+1, 1024*width-3}
        positions.update(1+k*1024*width for k in range(segments))
        positions.update(random.Random(123).sample(range(1, head+1), 128))
        seen = set()
        for pos in sorted(positions):
            reply = request(p, 'replay', start=pos)
            assert reply['status']=='ok' and reply['head']==head and reply['records']
            for seq, row in enumerate(reply['records'], pos):
                i = (seq-1)//width//repeat % subjects
                assert row == dict(sequence=seq, **fixture_write(i, (seq-1)%width))
                seen.add(seq)
        phase('sampled', start, len(positions), 'pages', len(seen), 'distinct records', len(seen)*length)
        start = time.monotonic()
        for pattern, actual in [(subject, expected), ('bench.*', head), (name(5000), expected+5000*repeat*width)]:
            if actual>head:
                actual = max(0, actual-cycle)
            reply = rpc(p, 'commit', filter=pattern, expected=head+1, batch=[item])
            assert reply['status']=='conflict' and reply['actual']==actual, reply
        for i in range(subjects):
            actual = expected+i*repeat*width
            if actual>head:
                actual = max(0, actual-cycle)
            reply = rpc(p, 'commit', filter=name(i), expected=head+1,
                        batch=[dict(subject=name(i), payload='probe')])
            assert reply['status']=='conflict' and reply['actual']==actual, reply
        assert not stats
        reply = rpc(p, 'commit', filter=subject, expected=expected, batch=[item])
        assert reply['status']=='ok' and reply['head']==head+1, reply
        phase('conditional', start)
    with cluster(head+1) as p:
        start = time.monotonic()
        reply = rpc(p, 'commit', filter=subject, expected=expected, batch=[item])
        assert reply['status']=='conflict' and reply['actual']==head+1
        assert rpc(p, 'replay', start=head)['records']==[
            dict(sequence=head, **fixture_write((head-1)//width//repeat % subjects, width-1)),
            dict(sequence=head+1, **item)]
        assert rpc(p, 'commit', filter='bench.>', expected=head+1, batch=[item])['status']=='ok'
        phase('restart checks', start)


def noise(seq):
    return dict(subject=name(seq%subjects), payload=random.Random(seq).randbytes(length//2).hex())


def ingest(writes):
    command('init-s3')
    head = 0
    with cluster(0) as p:
        start = time.monotonic()
        for _ in range(writes):
            reply = request(p, 'commit', filter='>', expected=head,
                            batch=[noise(i) for i in range(head+1, head+width+1)])
            assert reply['status'] in ('ok', 'conflict') and reply['head']==head+width
            head += width
        phase('client', start, head, 'records', head*length, 'payload bytes')
    downtime = time.monotonic()
    for p in ports:
        shutil.rmtree(root/str(p))
    command('pack-s3')
    assert not any(key.startswith('_slots_') for key in tags)
    command('restore-s3')
    with cluster(head) as p:
        start = time.monotonic()
        report('stop to restored quorum', downtime)
        cursor = 1
        while cursor<=head:
            reply = request(p, 'replay', start=cursor)
            assert reply['status']=='ok' and reply['records'] and reply['head']==head
            for row in reply['records']:
                assert row==dict(sequence=cursor, **noise(cursor))
                cursor += 1
        assert cursor==head+1
        phase('full replay', start, head, 'verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--segments', type=int)
    mode.add_argument('--writes', type=int)
    args = parser.parse_args()
    if not __debug__ or (args.segments or args.writes or 0)<1:
        parser.error('enable assertions and specify a positive count')
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        root, bucket = Path(tmp)/'cluster', Path(tmp)/'bucket'
        root.mkdir()
        bucket.mkdir()
        with HTTPServer(('127.0.0.1', ports[-1]+1), Storage) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            if args.segments:
                samples(args.segments)
            else:
                ingest(args.writes)

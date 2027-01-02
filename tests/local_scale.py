"""Opt-in release voter tests. See docs/FILESYSTEM.md for setup and measurements."""
import argparse
import gzip
import json
import os
import random
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

from google_crc32c import value as crc

from pipeline_bench import frame, publisher, receive
from r3_test import Cluster, HERE, rpc


def subject(i):
    return f'bench.{i % 100000:05d}'


def payload(i):
    return f'{i:016d}'.ljust(62500, 'x')


def fixture(root, slots=200000):
    """Generate immutable packs independently of the server. Zero-based records."""
    root.mkdir()
    link = directory = digest = 0
    start = time.monotonic()
    for first in range(0, slots, 128):
        assert shutil.disk_usage(root).free > 10 * 2**30
        previous = link
        body = bytearray()
        entries = bytearray()
        names = {}
        last = min(first + 128, slots)
        for slot in range(first + 1, last + 1):
            writes = []
            for i in range((slot - 1)*8, slot*8):
                name = subject(i)
                names[name] = last*8-i-1
                writes.append('{"subject":"%s","payload":"%s"}' % (name, payload(i)))
            batch = ('[' + ','.join(writes) + ']').encode()
            digest = crc(struct.pack('<I', digest) + batch)
            record = struct.pack('<QQ', slot, 8) + b'r3.batch' + batch
            member = gzip.compress(struct.pack('<IQI', link, len(record), crc(record)) + record,
                                   compresslevel=1, mtime=0)
            link = crc(member)
            body += member
            entries += struct.pack('<III', len(member), 8, link)
        assert len(body) <= 2097152
        check = crc(bytes(body))
        (root/f'{last}-{check}.seg').write_bytes(body)
        index = struct.pack('<QIIII', last, directory, previous, check, last-first) + entries
        for name, after in names.items():
            index += struct.pack('<II', after, len(name)) + name.encode()
        directory = crc(index)
        (root/f'{last}-{directory}.idx').write_bytes(index)
        if last % 12800 == 0:
            print(last, round(time.monotonic()-start, 2))
    (root/'fixture.json').write_text(json.dumps(dict(last=slots, checksum=link,
                                                     directory=directory, digest=digest)))
    print('fixture', slots, digest, time.monotonic()-start)


def install(source, root, group, voter):
    meta = json.loads((source/'fixture.json').read_text())
    assert shutil.disk_usage(root.parent).free > 10 * 2**30
    root.mkdir()
    for path in source.iterdir():
        if path.suffix in ('.seg', '.idx'):
            shutil.copyfile(path, root/path.name)
            (root/path.name).chmod(0o444)
    head = dict(version=5, group=group, epoch='', last=meta['last'], packed=meta['last'],
                checksum=meta['checksum'], directory=meta['directory'], cleaning=False)
    data = json.dumps(head)
    (root/'manifest.json').write_text(json.dumps(dict(data=data, checksum=crc(data.encode()))))
    vote = json.dumps(dict(id=voter, group=group, base=meta['last'], promised=3,
                           tip=meta['checksum'])).encode()
    header = struct.pack('<4sQQI', b'R3V3', 0, len(vote), crc(vote))
    (root/'r3.json').write_bytes(header + struct.pack('<I', crc(header)) + vote)
    return meta


def elapsed(start):
    return round(time.monotonic() - start, 3)


def peak(proc):
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    return usage.ru_maxrss / (2**20 if sys.platform == 'darwin' else 1024)


def revisions(port, count):
    # All are known subjects. An expected revision of zero must conflict.
    start = time.monotonic()
    with publisher(port) as (sock, stream):
        for first in range(0, min(100000, count), 64):
            rows = range(first, min(first+64, count, 100000))
            sock.sendall(b''.join(frame('commit', filter=subject(i), expected=0,
                                        batch=[dict(subject=subject(i), payload='probe')])
                                  for i in rows))
            for i in rows:
                reply = receive(stream)
                expected = i + 1 + ((count-i-1)//100000)*100000
                assert reply['status']=='conflict' and reply['actual']==expected, (i, reply)
    print('revision checks', min(count, 100000), elapsed(start))


def sample(port, count, first, stop):
    while first < stop:
        reply = rpc(port, 'replay', start=first+1)
        assert reply['status']=='ok' and reply['head']==count and reply['records']
        for row in reply['records']:
            assert row == dict(sequence=first+1, subject=subject(first), payload=payload(first)), first
            first += 1


def probes(port, count):
    start = time.monotonic()
    rng = random.Random(6080)
    for i in [0, 7, 8, 1022, 1023, 1024, count-1] + [rng.randrange(count) for _ in range(64)]:
        if i < count:
            sample(port, count, i, i+1)
    print('TCP replay samples', elapsed(start))


def ingest(port, count, batches):
    start = time.monotonic()
    for _ in range(batches):
        values = [dict(subject=subject(i), payload=payload(i)) for i in range(count, count+8)]
        result = rpc(port, 'commit', filter='>', expected=count, batch=values)
        count += 8
        assert result['status']=='ok' and result['head']==count, result
    print('TCP ingest bytes', batches*500000, elapsed(start))
    return count


class Voters(Cluster):
    def __init__(self, root, binary):
        super().__init__(root)
        self.binary = binary
        self.peaks = []
        self.unexpected = []

    def start(self, port):
        self.nodes[port] = subprocess.Popen([self.binary, 'r3', self.root/str(port),
                                             str(port), self.group])

    def stop(self, port):
        proc = self.nodes.pop(port)
        # Popen.kill() can reap an exited child before wait4 collects RSS.
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        rss = peak(proc)
        print('peak MiB', port, round(rss, 3), 'exit', proc.returncode)
        self.peaks.append(rss)
        if proc.returncode != -signal.SIGKILL:
            self.unexpected.append((port, proc.returncode))

    def ready(self, count):
        start = time.monotonic()
        while elapsed(start) < 300:
            try:
                status = self.status()
                leaders = [p for p, r in status.items() if r['status']=='leader']
                if len(leaders)==1 and all(r['head']==count for r in status.values()):
                    print('ready', count, 'leader', leaders[0], elapsed(start))
                    return leaders[0]
            except (OSError, struct.error):
                pass
            time.sleep(.1)
        raise TimeoutError(count)


def replay(port, count):
    """Keep up to four one-shot requests outstanding. Check every byte in order."""
    import orjson

    start = time.monotonic()
    queue = deque()
    cursor = 0
    retries = 0
    try:
        for i in range(0, count, 8):
            while True:
                try:
                    while cursor < count and len(queue) < 4:
                        sock = socket.create_connection(('127.0.0.1', port), timeout=5)
                        queue.append(sock)
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 524288)
                        sock.sendall(frame('replay', start=cursor+1))
                        cursor += 8
                    with queue.popleft() as sock, sock.makefile('rb') as stream:
                        size, = struct.unpack('!I', stream.read(4))
                        assert 0 < size <= 1048576
                        data = stream.read(size)
                        if len(data) != size:
                            raise EOFError(f'{len(data)} of {size} bytes')
                    break
                except (OSError, EOFError, struct.error) as error:
                    # Only retry incomplete transport. Keep the same expected row.
                    while queue:
                        queue.popleft().close()
                    cursor = i
                    retries += 1
                    print('TCP retry', retries, 'sequence', i+1, error)
                    if retries > 10:
                        raise
            reply = orjson.loads(data)
            assert reply['status']=='ok' and reply['head']==count and len(reply['records'])==8, i
            for j, row in enumerate(reply['records'], i):
                assert row == dict(sequence=j+1, subject=subject(j), payload=payload(j)), j
            if (i+8) % 80000 == 0:
                print('verified TCP payload bytes', (i+8)*62500, elapsed(start))
    finally:
        for sock in queue:
            sock.close()


def audit(binary, root, port, group, meta):
    start = time.monotonic()
    proc = subprocess.Popen([binary, 'verify-local', root, str(port), group], stdout=subprocess.PIPE)
    with proc.stdout:
        output = proc.stdout.read().decode().splitlines()
    rss = peak(proc)
    print('offline verification', elapsed(start), 'peak MiB', rss, output[-1:])
    assert proc.returncode == 0 and rss < 64
    count = meta['last']*8
    assert output[-1] == (f"records={count} subjects={min(count,100000)} "
                          f"bytes={count*62500} digest={meta['digest']}")


def trial(root, binary, source=None, upgrade=None, full=False, verify=False):
    c = Voters(root, binary)
    count = 0
    for voter, port in enumerate(c.ports, 1):
        path = root/str(port)
        if source:
            meta = install(source, path, c.group, voter)
            count = meta['last']*8
        else:
            path.mkdir()
            subprocess.run([binary, 'init', path, str(port), c.group], check=True)
    if source:
        print('generated payload bytes', count*62500,
              'immutable file bytes', sum(p.stat().st_size for p in source.iterdir()
                                          if p.suffix in ('.seg', '.idx')))
        if verify:
            audit(binary, root/str(c.ports[0]), c.ports[0], c.group, meta)
    try:
        for port in c.ports:
            c.start(port)
        leader = c.ready(count)
        if count:
            probes(leader, count)
            revisions(leader, count)
            if full:
                replay(leader, count)
        initial = count
        count = ingest(leader, count, 133)
        probes(leader, count)
        c.ready(count)
        c.close()
        print('journal bytes after crash', [(root/str(p)/'r3.json').stat().st_size for p in c.ports])
        if upgrade:
            for path in root.glob('*/*'):
                if path.suffix in ('.seg', '.wal'):
                    path.chmod(0o444)
            c.binary = upgrade
        for port in c.ports:
            c.start(port)
        leader = c.ready(count)
        sample(leader, count, initial, count)
        probes(leader, count)
        revisions(leader, count)
        count = ingest(leader, count, 1)
        c.stop(leader)
        new = c.ready(count)
        count = ingest(new, count, 70)
        c.start(leader)
        c.ready(count)
        c.stop(new)
        final = c.ready(count)
        sample(final, count, initial, count)
        probes(final, count)
        count = ingest(final, count, 1)
        c.ready(count)
        print('voter file bytes', [sum(f.stat().st_size for f in (root/str(p)).iterdir())
                                   for p in c.ports])
    finally:
        c.close()
    assert not c.unexpected, c.unexpected
    if source:
        assert max(c.peaks) < 64


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('binary', type=Path)
    mode = args.add_mutually_exclusive_group()
    mode.add_argument('--fixture', type=Path)
    mode.add_argument('--upgrade', type=Path)
    args.add_argument('--tcp', action='store_true')
    args.add_argument('--verify', action='store_true')
    opts = args.parse_args()
    if (opts.verify or opts.tcp) and not opts.fixture:
        args.error('--tcp and --verify need --fixture')
    if not __debug__:
        args.error('enable assertions')
    if opts.fixture and not opts.fixture.exists():
        fixture(opts.fixture)
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        trial(Path(tmp), opts.binary, opts.fixture, opts.upgrade, opts.tcp, opts.verify)

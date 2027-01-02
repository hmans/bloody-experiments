"""Loopback fault test for the opt-in quorum policy. No external storage."""
from pathlib import Path
import signal
import subprocess
import threading
import tempfile
import time

from pipeline_bench import publisher, frame, receive
from r3_test import Cluster, BLOODSTREAM, HERE, PORT, rpc
from s3_link import serve


class Quorum(Cluster):
    url = f'http://127.0.0.1:{PORT+5}'

    def provision(self, command, success=True):
        result = subprocess.run([BLOODSTREAM, command, self.root, self.group, self.url],
                                capture_output=True, timeout=15)
        assert (result.returncode == 0) == success, result

    def command(self, port, mode='r3-quorum'):
        return [BLOODSTREAM, mode, self.root/str(port), str(port), self.group, self.url]

    def boot(self, head):
        for p in self.ports:
            self.nodes[p] = subprocess.Popen(self.command(p), stdout=subprocess.DEVNULL)
        return self.leader(head)

    def rejected(self, mode):
        result = subprocess.run(self.command(self.ports[0], mode), capture_output=True, timeout=3)
        assert result.returncode, result


def append(p, n, expected='ok'):
    result = rpc(p, 'commit', filter='orders.*', expected=n-1,
                 batch=[dict(subject=f'orders.{n%3}', payload=str(n))])
    assert result['status'] == expected, result
    if expected == 'ok':
        assert result['head'] == n and result['epoch'] and result['durability'] == 'quorum'


def progress(p, n):
    until = time.monotonic()+15
    while time.monotonic() < until:
        status = rpc(p, 'status')
        assert status['durability'] == 'quorum' and status['epoch']
        if status['archived'] == n:
            assert status['archived_slot'] == n
            return status['epoch']
        time.sleep(.02)
    raise AssertionError(status)


def replay(p, start, end):
    while start <= end:
        page = rpc(p, 'replay', start=start)
        assert page['status'] == 'ok' and page['head'] == end and page['records'], page
        for record in page['records']:
            assert record == dict(sequence=start, subject=f'orders.{start%3}', payload=str(start))
            start += 1
    assert start == end+1


def exercise(root, store):
    c = Quorum(root/'live')
    c.root.mkdir()
    apply = store.apply
    fault = None

    def interrupt(op, path, headers, body):
        if fault == 'offline' or (fault == 'readonly' and op == 'PUT'):
            return 503, b'', None
        return apply(op, path, headers, body)

    store.apply = interrupt
    c.provision('init-quorum')
    c.rejected('r3')
    c.rejected('r3-compact')
    try:
        p = c.boot(0)
        other = Quorum(root/"busy")
        other.root.mkdir()
        other.provision("restore-quorum", False)
        append(p, 1)
        epoch = progress(p, 1)
        fault = 'offline'
        for n in range(2, 9):
            append(p, n)
        c.stop(p)
        p = c.leader(8)
        replay(p, 2, 8)
        append(p, 8, 'conflict')
        for n in range(9, 66):
            append(p, n)
        append(p, 66, 'backpressure')
        assert progress(p, 1) == epoch
        c.close()
        fault = 'readonly'
        p = c.boot(65)
        replay(p, 1, 65)
        append(p, 66, 'backpressure')
        assert store.head['last'] == 1
        with publisher(p) as (sock, stream):
            packet = frame('commit', filter='orders.*', expected=65,
                           batch=[dict(subject='orders.0', payload='66')])
            sock.sendall(packet*2)
            assert [receive(stream)['status'] for _ in range(2)] == ['backpressure']*2
            fault = None
            progress(p, 65)
            append(p, 65, 'conflict')
            sock.sendall(packet)
            assert receive(stream)['head'] == 66
        progress(p, 66)
        for port in c.ports:
            assert (c.root/str(port)/'chosen').stat().st_size <= 64*2**20
    finally:
        c.close()

    restored = Quorum(root/'drained')
    restored.root.mkdir()
    restored.provision('restore-s3', False)
    restored.provision('restore-quorum')
    c.rejected('r3-quorum')
    try:
        p = restored.boot(66)
        replay(p, 1, 66)
        fresh = progress(p, 66)
        assert fresh != epoch
        fault = 'offline'
        append(p, 67)
    finally:
        restored.close()
    fault = None
    prefix = Quorum(root/'prefix')
    prefix.root.mkdir()
    prefix.provision('restore-quorum')
    restored.rejected('r3-quorum')
    try:
        p = prefix.boot(66)
        replay(p, 1, 66)
        assert progress(p, 66) != fresh
        append(p, 67)
        progress(p, 67)
    finally:
        prefix.close()


def damaged(root, store, catalog):
    c = Quorum(root)
    c.provision('init-quorum')
    original = store.objects['/r3-head.json']
    try:
        p = c.boot(0)
        append(p, 1)
        progress(p, 1)
        apply = store.apply
        blocked = True

        def outage(op, path, headers, body):
            if blocked:
                return 503, b'', None
            return apply(op, path, headers, body)

        store.apply = outage
        append(p, 2)
        if catalog:
            with store.lock:
                store.objects['/r3-head.json'] = original
        else:
            with (c.root/str(p)/'chosen').open('r+b') as data:
                data.seek(2*2**20)
                data.write(bytes(8))
        blocked = False
        assert c.nodes[p].wait(timeout=5) != 0
        assert store.head['last'] == 1
    finally:
        c.close()


def cold_repair(root, store):
    c = Quorum(root)
    c.provision('init-quorum')
    try:
        p = c.boot(0)
        spare = next(port for port in c.nodes if port != p)
        c.nodes[spare].send_signal(signal.SIGSTOP)
        # Force a missed heartbeat before the first append. Otherwise TCP
        # can queue the whole accept stream behind a suspended voter.
        time.sleep(.32)
        for n in range(1, 81):
            append(p, n)
            if n%32 == 0:
                progress(p, n)
        progress(p, 80)
        delay = store.delay
        cold = threading.Event()

        def hang(op, path):
            if path.startswith('/slots/') and op == 'GET':
                cold.set()
                return 1
            return delay(op, path)

        store.delay = hang
        c.nodes[spare].send_signal(signal.SIGCONT)
        assert cold.wait(5), (c.status(), store.stats)
        start = time.monotonic()
        append(p, 81)
        assert time.monotonic()-start < 1
        store.delay = delay
        progress(p, 81)
    finally:
        c.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        with serve(PORT+5, 37, 0, 0, 0) as store:
            exercise(Path(tmp), store)
    for case in (cold_repair, lambda root, store: damaged(root, store, False),
                 lambda root, store: damaged(root, store, True)):
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            with serve(PORT+5, 37, 0, 0, 0) as store:
                case(Path(tmp), store)
    print('Quorum outage, election, saturation, restart, resume and restore passed')

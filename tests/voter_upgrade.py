"""Opt-in offline upgrade from a real R3V3 or R3V2 server in all three policies."""
import argparse
from contextlib import nullcontext
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from r3_test import Cluster, HERE, PORT, rpc
from s3_link import serve


def check_wire(binary):
    # Independent #15 encoder. No socket is opened by init or verify-local.
    sys.path.insert(0, str(HERE/'benchmarks/journal'))
    from oracle import INITIAL, delta, frame, snapshot

    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        args = [tmp, '1111', INITIAL['group']]
        subprocess.run([binary, 'init', *args], check=True)
        path = Path(tmp)/'r3.json'
        log = frame(0, snapshot(dict(INITIAL, promised=0)), b'R3VB')
        assert path.read_bytes() == log
        batch = [dict(subject='room.a', payload='opaque "ß"\n\0🐝')]
        log += frame(len(log), delta(accept=batch, tip=0), b'R3DB')
        command = [binary, 'verify-local', *args]
        corrupt = log[:-1] + bytes([log[-1] ^ 1])
        path.write_bytes(corrupt)
        assert subprocess.run(command, capture_output=True).returncode != 0
        assert path.read_bytes() == corrupt
        path.write_bytes(log)
        subprocess.run(command, check=True, capture_output=True)
        v = dict(INITIAL, accepted=3, slot=1, value=batch)
        assert path.read_bytes() == frame(0, snapshot(v), b'R3VB')


def upgrade(c, old, new, mode, store, legacy):
    url = [f'http://127.0.0.1:{PORT+5}'] if store else []
    if store:
        init = 'init-quorum' if mode == 'quorum' else 'init-s3'
        subprocess.run([old, init, c.root, c.group, *url], check=True)
        if mode == 'quorum':
            apply = store.apply

            def readonly(op, path, headers, body):
                if op == 'PUT':
                    return 503, b'', None
                return apply(op, path, headers, body)

            store.apply = readonly
    command = 'r3-quorum' if mode == 'quorum' else 'r3'
    head = 0
    for binary, magic, count in [(old, legacy, 9), (new, b'R3VB', 2), (new, b'R3VB', 1)]:
        try:
            for port in c.ports:
                root = c.root/str(port)
                args = [root, str(port), c.group, *url]
                if not store and not head:
                    root.mkdir()
                    subprocess.run([old, 'init', *args], check=True)
                c.nodes[port] = subprocess.Popen([binary, command, *args], stdout=subprocess.DEVNULL)
            p = c.leader(head)
            for _ in range(count):
                ack = rpc(p, 'commit', filter='log', expected=head,
                          batch=[dict(subject='log', payload=str(head))])
                head += 1
                assert ack['status'] == 'ok' and ack['head'] == head, ack
            p = c.leader(head)
            replay = rpc(p, 'replay', start=1)
            assert replay['status'] == 'ok' and replay['head'] == head, (binary, head, replay)
            assert replay['records'] == [dict(sequence=i+1, subject='log', payload=str(i))
                                         for i in range(head)], (binary, head, replay)
            if mode == 'quorum':
                assert store.snapshot()[0]['last'] == 0
            if binary == old:
                # The last batch has two durable accepts, no learn and no
                # archive entry. The next election must recover it exactly once.
                p = c.leader(head)
                status = rpc(p, 'status')
                group = c.group
                if store:
                    group += ('/quorum/' if mode == 'quorum' else '/') + status['epoch']
                c.stop(p)
                for voter in c.nodes:
                    ack = rpc(voter, 'accept', group=group, start=head+1,
                              ballot=status['ballot'], batch=[dict(subject='log', payload=str(head))])
                    assert ack['status'] == 'ok', ack
                head += 1
        finally:
            c.close()
        for port in c.ports:
            journal = c.root/str(port)/'r3.json'
            assert journal.read_bytes().startswith(magic)
            with journal.open('ab') as out:
                out.write({b'R3V2': b'R3V2', b'R3V3': b'R3D3', b'R3VB': b'R3DB'}[magic])
            if binary == new:
                rejected = subprocess.run([old, command, journal.parent, str(port), c.group, *url],
                                          capture_output=True, timeout=5)
                assert rejected.returncode != 0
    print(mode, legacy, 'upgrade, restart and continued writes passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    parser.add_argument('--legacy', choices=['R3V2', 'R3V3'], default='R3V3')
    args = parser.parse_args()
    if not __debug__:
        parser.error('enable assertions for the upgrade checks')
    check_wire(args.new.resolve())
    for mode in ('local', 'quorum', 'object'):
        if shutil.disk_usage(HERE).free < 500*2**20:
            raise SystemExit('Less than 500 MiB free before cluster start')
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            with (nullcontext() if mode == 'local' else serve(PORT+5, 37, 0, 0, 0)) as store:
                upgrade(Cluster(tmp), args.old.resolve(), args.new.resolve(), mode, store, args.legacy.encode())

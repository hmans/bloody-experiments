"""Opt-in offline upgrade from a real R3V2 server in all three policies."""
import argparse
from contextlib import nullcontext
from pathlib import Path
import subprocess
import tempfile

from r3_test import Cluster, HERE, PORT, rpc
from s3_link import serve


def upgrade(c, old, new, mode, store):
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
    for binary, magic, count in [(old, b'R3V2', 9), (new, b'R3V3', 2), (new, b'R3V3', 1)]:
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
            rows = rpc(p, 'replay', start=1)['records']
            assert [r['payload'] for r in rows] == list(map(str, range(head)))
            if mode == 'quorum':
                assert store.snapshot()[0]['last'] == 0
        finally:
            c.close()
        for port in c.ports:
            assert (c.root/str(port)/'r3.json').read_bytes().startswith(magic)
    print(mode, 'R3V2 upgrade, restart and continued writes passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('enable assertions for the upgrade checks')
    for mode in ('local', 'quorum', 'object'):
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            with (nullcontext() if mode == 'local' else serve(PORT+5, 37, 0, 0, 0)) as store:
                upgrade(Cluster(tmp), args.old.resolve(), args.new.resolve(), mode, store)

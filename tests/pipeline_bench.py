"""One independent subject per in-flight lane. Check every ack against replay."""
import argparse
import json
import math
import socket
import statistics
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import r3_test as t


def frame(op, **fields):
    body = json.dumps(dict(v=1, op=op, **fields)).encode()
    return struct.pack('!I', len(body)) + body


def receive(stream):
    size, = struct.unpack('!I', stream.read(4))
    assert 0 < size <= 1048576
    return json.loads(stream.read(size))


@contextmanager
def publisher(port):
    with socket.create_connection(('127.0.0.1', port), timeout=5) as sock:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with sock.makefile('rb') as stream:
            sock.sendall(frame('publisher'))
            assert receive(stream)['status'] == 'ok'
            yield sock, stream


def measure(c, connections, depth, events, degraded=False):
    leader = c.leader(0)
    if degraded:
        c.stop(next(p for p in c.nodes if p != leader))
    barrier = threading.Barrier(connections+1, timeout=15)
    rounds = events // (connections*depth)
    assert rounds*connections*depth == events and rounds > 0

    def send(i):
        heads = [0]*depth
        results = []
        with publisher(leader) as (sock, stream):
            barrier.wait()
            for j in range(rounds):
                start = time.perf_counter()
                packet = bytearray()
                for k in range(depth):
                    lane = i*depth+k
                    subject = f'bench.p{lane}'
                    packet.extend(frame('commit', filter=subject, expected=heads[k],
                                        batch=[dict(subject=subject, payload=f'{lane}/{j}'.ljust(128,'.'))]))
                sock.sendall(packet)
                for k in range(depth):
                    ack = receive(stream)
                    elapsed = (time.perf_counter()-start)*1000
                    assert ack['status']=='ok' and ack['first']==ack['head']>heads[k], ack
                    heads[k] = ack['head']
                    results.append((heads[k],i*depth+k,j,elapsed))
        return results

    with ThreadPoolExecutor(connections) as pool:
        jobs = [pool.submit(send,i) for i in range(connections)]
        start = time.perf_counter()
        barrier.wait()
        replies = [item for job in jobs for item in job.result()]
        seconds = time.perf_counter()-start
    assert c.leader(events)==leader
    slots = t.rpc(leader,'status')['slot']-1
    replies.sort()
    cursor = 0
    while cursor < events:
        page = t.rpc(leader,'replay',start=cursor+1)['records']
        assert page
        for record in page:
            sequence, lane, j, _ = replies[cursor]
            cursor += 1
            assert cursor == sequence == record['sequence']
            assert record['subject'] == f'bench.p{lane}' and record['payload']==f'{lane}/{j}'.ljust(128,'.')
    times = sorted(x[3] for x in replies)
    print(f'{connections:3} {depth:4} {events:6} {events/seconds:8.1f} {events/slots:6.2f} '
          f'{statistics.median(times):7.2f} {times[math.ceil(.95*events)-1]:7.2f} '
          f'{times[math.ceil(.99*events)-1]:7.2f} {max(times):7.2f}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('cases', nargs='*', default=['1x1','8x1','32x1','128x1','1x8','1x32','1x128','8x16','8x64'])
    parser.add_argument('--events', type=int)
    parser.add_argument('--degraded', action='store_true')
    args = parser.parse_args()
    print('tcp  dep events    ops/s  group     p50     p95     p99     max')
    for case in args.cases:
        n,d = map(int,case.split('x'))
        t.run(lambda c: measure(c,n,d,args.events or max(256,n*d*128),args.degraded))

"""Integration and crash checks for R3 persistent publishing."""
import json
import socket
import struct
import subprocess
import time
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor

from group_test import history, request
from pipeline_bench import publisher, receive
from r3_test import run, rpc, HERE


def ordering(c):
    leader = c.leader(0)
    follower = next(p for p in c.ports if p != leader)
    assert rpc(follower, "publisher")["status"] == "ok"
    subprocess.run([HERE/'bin/pipeline-client', f'127.0.0.1:{follower}'], check=True, timeout=10)
    assert rpc(leader, 'status')['slot'] < 20
    with publisher(leader) as (sock, stream):
        data = request('a', count=2) + request('a') + request('b') + request('c', count=129)
        for part in (data[:2], data[2:9], data[9:]):
            sock.sendall(part)
            time.sleep(.005)
        replies = [receive(stream) for _ in range(4)]
        assert [x['status'] for x in replies] == ['ok','conflict','ok','invalid']
        assert replies[0]['first']==257 and replies[1]['actual']==258 and replies[2]['head']==259
        sock.sendall(request('wide','x'*60000,3) + request('next','y'*60000,3))
        assert [receive(stream)['head'] for _ in range(2)] == [262,265]
        sock.sendall(request('valid') + struct.pack('!I',1048577))
        assert receive(stream)['head']==266
        assert stream.read(1)==b''
    with publisher(follower) as (sock, stream):
        sock.sendall(request('relay.one') + request('relay.two'))
        sock.shutdown(socket.SHUT_WR)
        assert [receive(stream)['head'] for _ in range(2)] == [267,268]
        assert stream.read(1)==b''
    print('Blood client, ordered acknowledgements, partial and malformed frames, conflicts and overflow passed')


def fairness(c):
    port = c.leader(0)
    ballot = rpc(port, 'status')['ballot']
    with ExitStack() as stack:
        peers = [stack.enter_context(publisher(port)) for _ in range(128)]
        assert rpc(port, 'publisher')['status']=='unavailable'
        peers[0][0].sendall(b'\x00')
        stalled = peers[1][0]
        stalled.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024)
        # Repeated CAS conflicts exercise backpressure without growing the log.
        packet = request('slow',expected=99999)*4096
        def flood():
            try:
                for _ in range(32):
                    stalled.sendall(packet)
            except (BrokenPipeError, ConnectionResetError):
                return
            raise AssertionError('stalled publisher was not dropped')
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(flood)
            hot, replies = peers[2]
            for i in range(4):
                hot.sendall(b''.join(request(f'hot.{i}.{j}') for j in range(512)))
                sock, stream = peers[3]
                sock.sendall(request(f'cold.{i}'))
                assert rpc(port,'commit', filter='once.>',expected=0,
                           batch=[dict(subject=f'once.{i}',payload='ok')])['status']==('ok' if not i else 'conflict')
                assert receive(stream)['status']=='ok'
                assert all(receive(replies)['status']=='ok' for _ in range(512))
            future.result(timeout=7)
        assert peers[0][0].recv(1)==b''
        assert rpc(port,'status')['ballot']==ballot
        with publisher(port) as (sock, stream):
            sock.sendall(request('reused'))
            assert receive(stream)['status']=='ok'
    print('Publisher cap, slot reuse, stalled reader, partial timeout and mixed-mode progress passed')


def backlog(c):
    port = c.leader(0)
    with ExitStack() as stack:
        peers = [stack.enter_context(publisher(port)) for _ in range(128)]
        for i, (sock, _) in enumerate(peers):
            sock.settimeout(30)
            sock.sendall(request(f'large.{i}', 'x'*60000, 3))
        replies = [receive(stream) for _, stream in peers]
        assert all(r['status']=='ok' for r in replies)
        assert sorted(r['head'] for r in replies)==list(range(3,385,3))
        sock, stream = peers[0]
        sock.sendall(request('abandoned') + request('abandoned',expected=385))
        sock.shutdown(socket.SHUT_WR)
        assert [receive(stream)['head'] for _ in range(2)] == [385,386]
        assert stream.read(1)==b''
    print('Large request backlog and publisher half-close passed')


def failover(c):
    leader = c.leader(0)
    with publisher(leader) as (sock, stream):
        sock.sendall(b''.join(request(f'phase.{i}',count=2) for i in range(1024)))
        confirmed = [receive(stream) for _ in range(32)]
        assert all(r['head']==2*i+2 for i,r in enumerate(confirmed))
        c.stop(leader)
        try:
            while True:
                prefix = stream.read(4)
                if len(prefix) < 4:
                    break
                size, = struct.unpack('!I', prefix)
                body = stream.read(size)
                if len(body) != size:
                    break
                confirmed.append(json.loads(body))
        except ConnectionResetError:
            pass
        assert all(r['status']=='ok' and r['first']==2*i+1 and r['head']==2*i+2
                   for i,r in enumerate(confirmed))
    new = c.leader()
    records = history(new)
    assert len(records)>=2*len(confirmed) and len(records)%2==0
    assert all(r['subject']==f'phase.{i//2}' for i,r in enumerate(records))
    with publisher(new) as (sock, stream):
        sock.sendall(request('after'))
        assert receive(stream)['head']==len(records)+1
        for p in list(c.nodes):
            if p != new:
                c.stop(p)
        sock.sendall(request('minority')*2)
        assert stream.read(1)==b''
    assert rpc(new,'status')['head']==len(records)+1
    print('Leader kill with pending writes, explicit reconnect and quorum loss passed')


if __name__ == '__main__':
    run(ordering)
    run(fairness)
    run(backlog)
    run(failover)

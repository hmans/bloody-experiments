"""Loopback fault tests using three separate Bloodstream processes and disks."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import statistics
import sys
import signal
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from split_test import PORT, BLOODSTREAM, CLIENT, HERE, recv, process


def rpc(port, op, **fields):
    body = json.dumps(dict(v=1, op=op, **fields)).encode()
    with socket.create_connection(('127.0.0.1', port), timeout=3) as sock:
        sock.sendall(struct.pack('!I', len(body)) + body)
        return recv(sock)


class Cluster:
    def __init__(self, root):
        self.root = Path(root)
        self.ports = list(range(PORT+1, PORT+4))
        self.group = ','.join(map(str, self.ports))
        self.nodes = {}

    def start(self, port, init=False):
        root = self.root / str(port)
        args = [root, str(port), self.group]
        if init:
            root.mkdir()
            subprocess.run([BLOODSTREAM, 'init', *args], check=True)
        self.nodes[port] = subprocess.Popen([BLOODSTREAM, 'r3', *args], stdout=subprocess.DEVNULL)

    def stop(self, port):
        proc = self.nodes.pop(port)
        proc.kill()
        proc.wait()

    def status(self):
        return {p: rpc(p,'status') for p in self.nodes}

    def leader(self, head=None):
        for _ in range(120):
            try:
                status = self.status()
                leaders = [p for p, r in status.items() if r['status']=='leader']
                if len(leaders)==1 and (head is None or all(r['head']==head for r in status.values())):
                    return leaders[0]
            except OSError:
                pass
            time.sleep(.05)
        raise AssertionError(self.status())

    def close(self):
        for p in list(self.nodes):
            self.stop(p)


def exercise(c):
    leader = c.leader(0)
    print('Leader', leader)
    def write(port, head):
        batch = [dict(subject='demo.note',payload=str(i)) for i in range(head,head+2)]
        return rpc(port,'commit', filter='demo.>',expected=head,batch=batch)
    assert write(leader,0)['head']==2
    c.stop(leader)
    start=time.monotonic()
    nxt=c.leader(2)
    assert write(nxt,2)['head']==4
    print('First write after leader kill',round(time.monotonic()-start,3),'s')
    old = c.root / str(leader)
    for args in (['init', old, str(leader), c.group], ['r3', old, str(nxt), c.group],
                 [old, str(leader)], ['r3', old, str(leader), ','.join(reversed(c.group.split(',')))]):
        assert subprocess.run([BLOODSTREAM, *args], capture_output=True, timeout=3).returncode != 0
    c.start(leader)
    assert c.leader(4)==nxt
    c.stop(nxt)
    last=c.leader(4)
    assert write(last,4)['head']==6
    other=next(p for p in c.nodes if p!=last)
    c.stop(other)
    time.sleep(.35)
    assert rpc(last,'subscribe')['status']=='unavailable'
    assert write(last,6)['status']=='unavailable'
    c.start(other)
    c.start(nxt)
    final=c.leader(6)
    assert [r['payload'] for r in rpc(final,'replay')['records']]==list(map(str,range(6)))
    print('Rejoin, second failover and minority refusal passed')


def routed(c):
    leader = c.leader(0)
    ballot = rpc(leader, 'status')['ballot']
    x,y = [p for p in c.ports if p != leader]
    assert rpc(x, 'info', forwarded=True)['status'] == 'unavailable'
    def publish(port):
        subject = 'via.' + str(port)
        expected = 0
        for i in range(20):
            result = rpc(port, 'commit', filter=subject, expected=expected,
                         batch=[dict(subject=subject, payload=str(i))])
            assert result['status']=='ok', result
            expected = result['head']
    with ThreadPoolExecutor(2) as workers:
        list(workers.map(publish, [x,y]))
    assert rpc(leader,'status')['ballot'] == ballot
    records = rpc(leader,'replay',start=1)['records']
    assert len(records)==40
    for p in (x,y):
        assert rpc(p,'info')['head']==40
        assert rpc(p,'replay',start=1)['records']==records
    print('Concurrent commits through both followers, replay and one-hop limit passed')


def web_seeds(c,leader):
    x,y=[p for p in c.ports if p!=leader]
    return [f'127.0.0.1:{p}' for p in (x,y)]


def browsers(c):
    leader = c.leader()
    x,y=[p for p in c.ports if p!=leader]
    first,second=web_seeds(c,leader)
    with process(CLIENT,'web',first,PORT) as a, process(CLIENT,'web',second,PORT+4) as b:
        with subprocess.Popen(['node','bloodychat/ui/r3.mjs'], cwd=HERE, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as test:
            try:
                def step(expected):
                    got=test.stdout.readline().strip()
                    assert got==expected,(got,expected)
                def resume(value):
                    test.stdin.write(str(value)+'\n')
                    test.stdin.flush()
                step(f'freeze {x} {y}')
                assert c.leader(3)==leader
                ballot=rpc(leader,'status')['ballot']
                c.nodes[x].send_signal(signal.SIGSTOP)
                resume(next(p for p in c.ports if p!=x))
                step('thaw')
                assert rpc(leader,'status')['ballot']==ballot
                c.nodes[x].send_signal(signal.SIGCONT)
                # Allow the 500 ms voter backoff and a heartbeat before a second failure.
                time.sleep(1)
                assert rpc(leader,'status')['ballot']==ballot
                assert c.leader(3)==leader
                resume('ok')
                step('follower')
                c.stop(y)
                resume(next(p for p in c.ports if p!=y))
                step('restored')
                assert rpc(leader,'status')['ballot']==ballot
                c.start(y)
                assert c.leader(4)==leader
                print('Separate Bloodflow nodes, freeze, follower kill and live post passed. Presence left the journal unchanged.')
                resume('ok')
                step('kill')
                start = time.monotonic()
                c.stop(leader)
                test.stdin.write('ok\n')
                test.stdin.flush()
                assert test.stdout.readline().strip() == 'delivered'
                print('Leader kill to post visible in both browsers', round(time.monotonic()-start,3),'s')
                if os.getenv('LONG_OUTAGE'):
                    step('minority')
                    c.stop(x)
                    time.sleep(int(os.environ.get('OUTAGE_SECONDS',48)))
                    c.start(x)
                    restored = c.leader(6)
                    print('Ballot before post',rpc(restored,'status')['ballot'])
                    resume('ok')
                    try:
                        step('recovered')
                    finally:
                        print('Ballot after post',rpc(restored,'status')['ballot'], 'head',rpc(restored,'status')['head'])
                    print('Quorum loss, same browser sockets and resumed delivery passed')
                    resume('ok')
                step('crash')
                b.kill()
                resume('ok')
                assert test.wait(timeout=15)==0
                assert a.poll() is None
            finally:
                if test.poll() is None:
                    test.kill()
        c.start(leader)
        new = c.leader(7 if os.getenv('LONG_OUTAGE') else 6)
        assert new != leader
        print('Two browsers exchanged posts after failover and the former leader caught up')


def suspend(c):
    leader = c.leader(0)
    ballot = rpc(leader, 'status')['ballot']
    with socket.create_connection(('127.0.0.1', leader), timeout=2) as idle:
        time.sleep(1)
        assert not idle.recv(1)
    assert rpc(leader, 'status')['ballot'] == ballot
    port = next(p for p in c.nodes if p != leader)
    c.nodes[port].send_signal(signal.SIGSTOP)
    start = time.monotonic()
    head = 0
    try:
        while time.monotonic() - start < 42:
            status = rpc(leader,'status')
            assert status['status']=='leader' and status['ballot']==ballot, status
            result = rpc(leader, 'commit', filter='test', expected=head,
                         batch=[dict(subject='test', payload='pause')])
            assert result['status']=='ok'
            head += 1
            time.sleep(.25)
    finally:
        c.nodes[port].send_signal(signal.SIGCONT)
    assert c.leader(head)==leader
    print('Silent client and 42 s suspended follower passed,', head, 'writes')


def interrupted(c):
    # Stop the coordinator before it can announce a decision. Drive its
    # phase-two messages directly and crash both voters before any learn.
    leader = c.leader(0)
    ballot = rpc(leader, 'status')['ballot']
    voters = [p for p in c.ports if p != leader]
    c.stop(leader)
    batch = [dict(subject='lab.note', payload=x) for x in ('one', 'two')]
    for p in voters:
        assert rpc(p, 'accept', start=1, group=c.group, ballot=ballot, batch=batch)['status']=='ok'
    for p in voters:
        c.stop(p)
    for p in voters:
        c.start(p)
    replacement = c.leader(2)
    assert [r['payload'] for r in rpc(replacement, 'replay')['records']] == ['one', 'two']
    c.start(leader)
    c.leader(2)
    for p in c.ports:
        c.stop(p)
    for p in c.ports:
        c.start(p)
    recovered = c.leader(2)
    assert [r['payload'] for r in rpc(recovered, 'replay')['records']] == ['one', 'two']
    print('Interrupted second vote and full restart recovered both records')


def checkpoint_restart(c):
    leader = c.leader(0)
    expected = []
    for end in (64, 330, 331):
        for i in range(len(expected), end):
            # The middle run crosses the 256-transition rotation limit.
            value = str(i) + 'x' * 6000
            ack = rpc(leader, 'commit', filter='log', expected=i,
                      batch=[dict(subject='log', payload=value)])
            if ack['status'] != 'ok' or ack['head'] != i+1:
                states = {}
                for port, node in c.nodes.items():
                    try:
                        states[port] = rpc(port, 'status')
                    except OSError as err:
                        states[port] = (str(err), node.poll())
                raise AssertionError((i, leader, ack, states))
            expected.append(value)
        c.leader(end)
        for port in c.ports:
            c.stop(port)
        for port in c.ports:
            if end == 330:
                with (c.root / str(port) / 'r3.json').open('ab') as votes:
                    votes.write(b'R3DB')
            c.start(port)
        leader = c.leader(end)
        actual = []
        while len(actual) < end:
            page = rpc(leader, 'replay', start=len(actual)+1)
            assert page['records']
            actual.extend(record['payload'] for record in page['records'])
        assert actual == expected
    print('Checkpoint overlap, journal replacement, torn tail and continued writes passed')


def route_bench(c):
    """Time the three Bloodstream calls in a sequential BloodyChat post."""
    from pipeline_bench import publisher, frame, receive
    leader = c.leader(0)
    follower = next(p for p in c.ports if p!=leader)
    samples = {leader:[], follower:[]}
    with publisher(leader) as direct, publisher(follower) as relay:
        head = 0
        for i in range(210):
            paths = [(leader,direct), (follower,relay)]
            if i%2:
                paths.reverse()
            for port,(sock,stream) in paths:
                packet = frame('commit',filter='bench',expected=head,
                               batch=[dict(subject='bench',payload='a'*128)])
                start = time.monotonic()
                assert rpc(port,'info')['head']==head
                sock.sendall(packet)
                reply = receive(stream)
                head += 1
                assert reply['status']=='ok' and reply['head']==head
                assert rpc(port,'replay',start=head)['records'][0]['sequence']==head
                elapsed = (time.monotonic()-start)*1000
                if i>=10:
                    samples[port].append(elapsed)
    for port,values in samples.items():
        print('leader' if port==leader else 'follower',
              f'median {statistics.median(values):.2f} ms, p95 {sorted(values)[189]:.2f} ms')


def bench(port):
    samples = []
    for i in range(200):
        start = time.monotonic()
        result = rpc(port, 'commit', filter='bench.>', expected=i,
                     batch=[dict(subject='bench.note', payload='a'*128)])
        assert result['status'] == 'ok' and result['head'] == i+1
        samples.append((time.monotonic()-start)*1000)
    print(f'median {statistics.median(samples):.2f} ms, p95 {sorted(samples)[189]:.2f} ms, p99 {sorted(samples)[197]:.2f} ms, max {max(samples):.2f} ms')


def run(test):
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        cluster = Cluster(tmp)
        try:
            for p in cluster.ports:
                cluster.start(p, True)
            test(cluster)
        finally:
            cluster.close()


if __name__ == '__main__':
    if '--route-bench' in sys.argv:
        run(route_bench)
    elif '--suspend' in sys.argv:
        run(suspend)
    elif '--bench' in sys.argv:
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp, process(BLOODSTREAM, tmp, PORT):
            print('R1', end=' ')
            bench(PORT)
        print('R3', end=' ')
        run(lambda c: bench(c.leader(0)))
        print('R3 with one down', end=' ')
        def degraded(c):
            leader = c.leader(0)
            c.stop(next(p for p in c.nodes if p != leader))
            bench(leader)
        run(degraded)
    else:
        run(routed)
        run(exercise)
        run(interrupted)
        run(checkpoint_restart)
        run(browsers)

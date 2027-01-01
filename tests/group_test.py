"""Ordered bursts over actual sockets. SIGSTOP queues requests before admission."""
from contextlib import contextmanager, ExitStack
import json
import signal
import socket
import struct
import time
from r3_test import rpc, recv, run


def request(subject, payload='ok', count=1, **fields):
    item = dict(subject=subject, payload=payload)
    body = json.dumps(dict(v=1, op='commit', filter=subject, batch=[item]*count, **fields)).encode()
    return struct.pack('!I', len(body)) + body


@contextmanager
def burst(c, port, packets):
    with ExitStack() as stack:
        leader = c.nodes[port]
        leader.send_signal(signal.SIGSTOP)
        clients = []
        try:
            for packet in packets:
                sock = stack.enter_context(socket.create_connection(('127.0.0.1', port), timeout=3))
                sock.sendall(packet[:16384])
                clients.append(sock)
        finally:
            leader.send_signal(signal.SIGCONT)
        for sock, packet in zip(clients, packets):
            sock.sendall(packet[16384:])
        yield clients


def history(port):
    records = []
    while True:
        page = rpc(port, 'replay', start=len(records)+1)
        records.extend(page['records'])
        if len(records) == page['head']:
            return records
        assert page['records']


def ordered(c):
    port = c.leader(0)
    before = rpc(port, 'status')
    with burst(c, port, [request(f'p{i}',count=2) for i in range(64)]) as clients:
        for i,sock in enumerate(clients):
            reply = recv(sock)
            assert reply['status']=='ok' and (reply['first'],reply['head'])==(2*i+1,2*i+2)
    assert rpc(port, 'status')['slot'] - before['slot'] < 64
    with burst(c,port,[request('race')]*12) as clients:
        assert recv(clients[0])['head']==129
        for sock in clients[1:]:
            reply=recv(sock)
            assert reply['status']=='conflict' and reply['actual']==reply['head']==129
    partial=request('half')
    with burst(c,port,[request('before'),partial[:7],request('after')]) as clients:
        assert recv(clients[0])['head']==130
        clients[1].sendall(partial[7:])
        assert recv(clients[1])['head']==131
        assert recv(clients[2])['head']==132
    assert rpc(port,'status')['ballot']==before['ballot']
    packets=[request('wide','a'*60000,3),request('wider','b'*60000,3),
             request('alone','c'*60000,14),request('last')]
    with burst(c,port,packets) as clients:
        assert [recv(sock)['head'] for sock in clients]==[135,138,152,153]
    expected=history(port)
    assert len(expected)==153
    c.stop(port)
    assert history(c.leader(153))==expected
    print('Ranges, conflicts, partial frame, size boundaries and grouped failover passed')


def crashes(c):
    port=c.leader(0)
    known=set()
    for round_no, delay in enumerate([0,0.008,0.012,0.015,0.080]):
        keys=[f'p{round_no}_{i}' for i in range(64)]
        with burst(c,port,[request(key,count=2) for key in keys]) as clients:
            time.sleep(delay)
            c.stop(port)
            for key, client in zip(keys,clients):
                try:
                    reply=recv(client)
                except (OSError,struct.error):
                    continue
                assert reply['status']=='ok' and reply['head']==reply['first']+1
                known.add(key)
        new=c.leader()
        records=history(new)
        subjects=[r['subject'] for r in records]
        assert subjects[::2]==subjects[1::2]
        assert len(set(subjects))==len(subjects)//2 and known.issubset(subjects)
        c.start(port)
        c.leader(len(records))
        port=new
    assert 0 < len(known) < 320
    print('Five leader kills,',len(known),'acknowledged batches,',len(records)//2,'recovered whole')


def minority(c):
    # Right after election the next heartbeat is still in the future.
    # A conflict based on a speculative first write must not escape.
    leader = c.leader(0)
    for p in c.ports:
        if p != leader:
            c.stop(p)
    with burst(c, leader, [request('same'), request('same')]) as clients:
        for sock in clients:
            assert sock.recv(1) == b''
    status = rpc(leader, 'status')
    assert status['head'] == 0 and status['status'] == 'follower'
    print('Quorum loss withheld both the write and its dependent conflict')


if __name__=='__main__':
    run(ordered)
    run(minority)
    run(crashes)

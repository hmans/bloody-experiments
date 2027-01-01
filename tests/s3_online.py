"""Opt-in SIGKILL and RSS trial. Use a release build on loopback."""
import argparse
import collections
import json
import os
from pathlib import Path
import shutil
import signal
import statistics
import struct
import subprocess
import tempfile
import threading
import time
from http.server import HTTPServer

import s3_packs as s

nodes = {}
peaks = collections.defaultdict(list)
cuts = ['body', 'index', 'publish', 'delete']
victim = None
killed = threading.Event()
head = {}
active = False
overlap = set()


class Storage(s.Storage):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # interrupted client

    def send_response(self, code, message=None):
        global head, active
        key = self.key()
        point = None
        if self.command == 'GET' and key.startswith('_slots_') and code == 200 and not head.get('cleaning'):
            # Only the packer reads older loose members during sequential ingestion.
            if head['last']>head['packed']+64 and int(key.split('_')[-1].split('-')[0])==head['packed']+1:
                active = True
        if self.command == 'PUT' and code == 200:
            if key.startswith('_packs_'):
                if key.endswith('.idx'):
                    point = 'index'
                elif key.endswith('.seg'):
                    point = 'body'
            elif key == '_r3-head.json':
                fresh = json.loads(json.loads((s.bucket/key).read_bytes())['data'])
                if fresh['last'] > head.get('last', 0) and active:
                    overlap.add(fresh['last'])
                if fresh.get('cleaning') and not head.get('cleaning'):
                    point = 'publish'
                if not fresh.get('cleaning') and head.get('cleaning'):
                    active = False
                head = fresh
        if self.command == 'DELETE' and code == 204:
            point = 'delete'
        if victim and cuts and point == cuts[0] and not killed.is_set():
            nodes[victim].kill()  # after applying the operation, before its reply
            print('SIGKILL', victim, cuts.pop(0), head['last'], head['packed'], len(s.tags))
            active = False
            killed.set()
        super().send_response(code, message)

    def do_DELETE(self):
        if self.key() not in s.tags:
            self.send_response(204)
            self.end_headers()
        else:
            super().do_DELETE()


def start(p):
    nodes[p] = subprocess.Popen([s.BLOODSTREAM, 'r3-compact', s.root/str(p), str(p),
                                 s.group, s.url], stdout=subprocess.DEVNULL)


def stop(p):
    proc = nodes.pop(p)
    if not killed.is_set() or p != victim:
        proc.kill()
    peaks[p].append(s.wait(proc))
    assert proc.returncode == -9 and peaks[p][-1] < 64, peaks


def leader(expected=None):
    until = time.monotonic()+180
    while time.monotonic()<until:
        try:
            status = {p: s.rpc(p, 'status') for p in nodes}
            leaders = [p for p, r in status.items() if r['status']=='leader']
            if len(leaders)==1 and (expected is None or all(
                    r['head']==expected for r in status.values())):
                return leaders[0]
        except (OSError, struct.error):
            pass
        time.sleep(.05)
    raise TimeoutError('election')


def boot(expected):
    for p in s.ports:
        start(p)
    return leader(expected)


def drain(last,writes_count):
    until = time.monotonic()+90
    while head['cleaning'] or last-head['packed']>64:
        assert time.monotonic()<until, head
        time.sleep(.05)
    loose = sum(k.startswith('_slots_') for k in s.tags)
    assert loose==last-head['packed'], (head, loose)
    assert sum(k.endswith('.idx') for k in s.tags)==(last-writes_count)//1024+(writes_count-loose)//4
    assert sum(k.startswith('_packs_') and k.endswith('.seg') for k in s.tags)==sum(
        k.endswith('.idx') for k in s.tags)
    print('packed', head['packed'], 'loose', loose, 'objects', len(s.tags), 'bytes', sum(s.sizes.values()))


def replay(p, first, end):
    cursor = first
    while cursor<=end:
        reply = s.request(p, 'replay', start=cursor)
        assert reply['status']=='ok' and reply['records'] and reply['head']==end
        for row in reply['records']:
            assert row==dict(sequence=cursor, **s.noise(cursor))
            cursor += 1
    assert cursor==end+1


def trial(segments, writes):
    global victim
    base = s.fixture(segments) if segments else 0
    s.command('restore-s3' if base else 'init-s3')
    p = boot(base)
    last = base//s.width
    times = []
    interrupted = []
    lag = None
    begin = time.monotonic()
    for i in range(writes):
        first = base+i*s.width
        batch = [s.noise(j) for j in range(first+1,first+s.width+1)]
        if cuts:
            victim = p
        elif lag is None and not killed.is_set():
            lag = next(q for q in nodes if q!=p)
            os.kill(nodes[lag].pid, signal.SIGSTOP)
            paused = i
        t = time.monotonic()
        while True:
            if killed.is_set():
                stop(victim)
                dead = victim
                victim = None
                killed.clear()
                p = leader()
                start(dead)
                p = leader(head['last']*s.width)
                victim = p if cuts else None
                interrupted.append(i)
            try:
                reply = s.rpc(p,'commit',filter='>',expected=first,batch=batch)
                if reply['status'] in ('ok','conflict'):
                    assert reply['head']==first+s.width, reply
                    break
            except (OSError,struct.error):
                pass
            if not killed.is_set():
                assert time.monotonic()-t < 30
                time.sleep(.05)
        times.append((time.monotonic()-t)*1000)
        if i%16==15 and not killed.is_set():
            try:
                page = s.rpc(p,'replay',start=base+1)
                assert page['status']=='ok' and page['records']
                for seq,row in enumerate(page['records'],base+1):
                    assert row==dict(sequence=seq,**s.noise(seq))
            except (OSError,struct.error):
                assert killed.is_set()
    end = base+writes*s.width
    assert not cuts and lag and writes-paused>64 and overlap, (cuts,lag,overlap)
    drain(last+writes,writes)
    assert head['packed']>last+paused
    os.kill(nodes[lag].pid, signal.SIGCONT)
    leader(end)
    stop(p)
    p = leader(end)
    during = sorted(times[k-last-1] for k in overlap)
    print('overlap count and latency ms median/p95/max',len(during),statistics.median(during),
          during[int(.95*len(during))],max(during))
    s.phase('writes and repair',begin, 'records', end-base, 'bytes',(end-base)*s.length,
            'interruptions',interrupted,'latency ms median/p95/max',
            statistics.median(times),sorted(times)[int(.95*writes)],max(times))
    replay(p,base+1,end)
    for q in list(nodes):
        stop(q)
    for q in s.ports:
        shutil.rmtree(s.root/str(q))
    s.stats.clear()
    s.command('restore-s3')
    p = boot(end)
    replay(p,base+1,end)
    if base:
        for pos in (1,base):
            row = s.request(p,'replay',start=pos)['records'][0]
            assert row==dict(sequence=pos, **s.fixture_write((pos-1)//s.width//s.repeat%s.subjects,
                                                            (pos-1)%s.width))
        # This fixture ends on a complete cycle of the 8192 subjects.
        cycle = s.subjects*s.repeat*s.width
        if base%cycle==0:
            for i in range(s.subjects):
                expected = end-(end-i)%s.subjects
                if expected<=base:
                    expected = base-cycle+(i+1)*s.repeat*s.width
                item = dict(subject=s.name(i),payload='probe')
                reply = s.rpc(p,'commit',filter=item['subject'],expected=end+1,batch=[item])
                assert reply['status']=='conflict' and reply['actual']==expected, reply
            print('verified subject heads',s.subjects)
    ack = s.rpc(p,'commit',filter='>',expected=end,batch=[s.noise(end+1)])
    assert ack['status']=='ok' and ack['head']==end+1
    print('verified live and wiped',end-base,'records')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--segments',type=int,default=0)
    parser.add_argument('--writes',type=int,default=256)
    args = parser.parse_args()
    if not __debug__ or args.writes<192 or args.segments<0:
        parser.error('enable assertions, use at least 192 writes and a nonnegative segment count')
    with tempfile.TemporaryDirectory(dir=s.HERE/'.context') as tmp:
        s.root, s.bucket = Path(tmp)/'cluster', Path(tmp)/'bucket'
        s.root.mkdir()
        s.bucket.mkdir()
        with HTTPServer(('127.0.0.1',s.ports[-1]+1),Storage) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                trial(args.segments,args.writes)
            finally:
                for q in list(nodes):
                    stop(q)
                print('node peaks MiB',dict(peaks))
                server.shutdown()

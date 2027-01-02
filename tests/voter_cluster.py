"""Opt-in paired R3 release measurements. See docs/BINARY-VOTES.md."""
import argparse
from collections import Counter
from contextlib import nullcontext
import json
import math
from pathlib import Path
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from time import monotonic as now, sleep

from r3_test import Cluster, HERE, PORT, rpc
from s3_link import serve
from s3_scale import wait
from split_test import recv

sys.path.insert(0, str(HERE/'benchmarks/journal'))
from recovery import chat, encode


def launch(c, binary, mode, url, init):
    for p in c.ports:
        root = c.root/str(p)
        if init and not url:
            root.mkdir()
            subprocess.run([binary, 'init', root, str(p), c.group], check=True)
        command = 'r3-quorum' if mode == 'quorum' else 'r3'
        c.nodes[p] = subprocess.Popen([binary, command, root, str(p), c.group, *url],
                                      stdout=subprocess.PIPE)
    pending = [node.stdout for node in c.nodes.values()]
    heads = []
    while pending:
        ready, _, _ = select.select(pending, [], [], 30)
        assert ready
        for stream in ready:
            line = stream.readline()
            assert line.startswith(b'Bloodstream ready'), line
            heads.append(int(line.split()[-1]))
            pending.remove(stream)
    return heads


def crash(c):
    for node in c.nodes.values():
        node.kill()
    peaks = [wait(node) for node in c.nodes.values()]
    for node in c.nodes.values():
        assert node.returncode == -9
        node.stdout.close()
    c.nodes.clear()
    return peaks


def publish(c, leader, frames):
    acks, times, retries = [], [], Counter()
    start = now()
    for i, frame in enumerate(frames, 1):
        before = now()
        for attempt in range(1000):
            try:
                with socket.create_connection(('127.0.0.1', leader), timeout=3) as sock:
                    sock.sendall(frame)
                    reply = recv(sock)
                status = reply['status']
            except (OSError, struct.error, ValueError):
                status = 'unknown'
            if status == 'ok':
                assert reply['head'] == i*64
                break
            if attempt and status == 'conflict' and reply['actual'] == i*64:
                break  # Only this publisher can advance the revision.
            retries[status] += 1
            if status == 'backpressure':
                sleep(.005)
            else:
                assert status in ('unknown', 'unavailable'), status
                leader = c.leader()
        else:
            raise TimeoutError(retries)
        acks.append(now())
        times.append((acks[-1]-before)*1000)
    return start, acks, sorted(times), retries


def trial(c, binary, mode, store, batches, frames, name):
    url = [f'http://127.0.0.1:{PORT+5}'] if store else []
    swaps = {}
    if store:
        init = 'init-quorum' if mode == 'quorum' else 'init-s3'
        subprocess.run([binary, init, c.root, c.group, *url], check=True)
        apply = store.apply

        def trace(op, path, headers, body):
            result = apply(op, path, headers, body)
            if path == '/r3-head.json' and op == 'PUT' and result[0] == 200:
                swaps[store.head['last']] = now()
            return result

        store.apply = trace
    n = len(batches)
    head = n*64
    try:
        assert launch(c, binary, mode, url, True) == [0]*3
        start, acks, times, retries = publish(c, c.leader(0), frames)
        end = acks[-1]
        peak = drain = lag = 0
        if store:
            while store.snapshot()[0]['last'] != n:
                assert now()-end < 60
                sleep(.002)
            drain = max(0, swaps[n]-end)
            archived = 0
            for i, stamp in enumerate(acks, 1):
                while archived < i and swaps[archived+1] <= stamp:
                    archived += 1
                peak = max(peak, i-archived)
                lag = max(lag, swaps[i]-stamp)
            assert peak <= (64 if mode == 'quorum' else 0)
        c.leader(head)
        rss = crash(c)
        free = shutil.disk_usage(c.root).free
        sizes = []
        for port in c.ports:
            journal = c.root/str(port)/'r3.json'
            with journal.open('rb') as f:
                assert f.read(4) == (b'R3VB' if name == 'binary' else b'R3V3')
            sizes.append(journal.stat().st_size)
        boot = now()
        heads = launch(c, binary, mode, url, False)
        loaded = now()
        while now()-boot < 45:
            states = c.status()
            leaders = [p for p, r in states.items() if r['status']=='leader']
            if len(leaders)==1 and all(r['head']==head and r['slot']==n+1 for r in states.values()):
                leader = leaders[0]
                reply = rpc(leader, 'info')
                if reply['status']=='ok' and reply['head']==head:
                    break
            sleep(.005)
        else:
            raise TimeoutError(states)
        usable = now()
        for i, batch in enumerate(batches):
            reply = rpc(leader, 'replay', start=i*64+1)
            assert reply['head']==head and reply['records']==[
                dict(item, sequence=i*64+j) for j, item in enumerate(batch, 1)]
        verified = now()
        restart_rss = crash(c)
    except Exception:
        print(mode, name, {p: node.poll() for p, node in c.nodes.items()},
              'free bytes', shutil.disk_usage(c.root).free, file=sys.stderr)
        raise
    finally:
        c.close()
    return dict(free_bytes=free, eps=head/(end-start), drained_eps=head/(end-start+drain),
                latency_ms=[times[math.ceil(q*n)-1] for q in (.5,.95,.99)],
                retries=retries, rss_mib=rss, restart_mib=restart_rss,
                bytes=sizes, peak_slots=peak, lag_ms=lag*1000, drain_ms=drain*1000,
                ready_heads=heads, load_ms=(loaded-boot)*1000,
                usable_ms=(usable-boot)*1000, verified_ms=(verified-boot)*1000)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--rounds', type=int, default=4)
    profiles = ['local', 'quorum', 'object', 'quorum-link', 'object-link']
    parser.add_argument('--profiles', nargs='+', default=profiles, choices=profiles)
    args = parser.parse_args()
    if not __debug__ or args.rounds < 2 or args.rounds%2:
        parser.error('enable assertions and use positive even rounds')
    batches = chat()
    frames = []
    for i, batch in enumerate(batches):
        body = encode(dict(v=1, op='commit', filter='room.>', expected=i*64, batch=batch))
        frames.append(struct.pack('!I', len(body)) + body)
    for r in range(args.rounds):
        for profile in args.profiles:
            mode = profile.split('-')[0]
            link = (2, .5, 32) if profile.endswith('-link') else (0, 0, 0)
            pair = [('json', args.base), ('binary', args.candidate)]
            for name, binary in (pair[::-1] if r%2 else pair):
                if shutil.disk_usage(HERE).free < 500*2**20:
                    raise SystemExit('Less than 500 MiB free before cluster start')
                with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
                    with (nullcontext() if mode=='local' else serve(PORT+5, 37, *link)) as store:
                        row = trial(Cluster(tmp), binary.resolve(), mode, store, batches, frames, name)
                    print(json.dumps(dict(profile=profile, round=r+1, codec=name, **row)), flush=True)

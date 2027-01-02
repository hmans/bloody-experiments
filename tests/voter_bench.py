"""Paired release runs on macOS arm64. See docs/VOTER-LOG.md."""
import argparse
from contextlib import nullcontext
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

from s3_durability import lag
from s3_link import serve
from s3_publish import online, publish_batches, s


def trial(binary, mode, delay, batches, store, probe):
    count = sum(map(len, batches))
    args = [s.url] if store else []
    command = 'r3-quorum' if mode == 'quorum' else 'r3'
    swaps, acks, peaks = {}, {}, []
    if store:
        init = 'init-quorum' if mode == 'quorum' else 'init-s3'
        subprocess.run([binary, init, s.root, s.group, s.url], check=True)
        apply = store.apply

        def record(op, path, headers, body):
            result = apply(op, path, headers, body)
            if path == '/r3-head.json' and op == 'PUT' and result[0] == 200:
                swaps[store.head['last']] = time.monotonic()
            return result

        store.apply = record
    try:
        traces = {}
        for port in s.ports:
            root = s.root/str(port)
            if not store:
                root.mkdir()
                subprocess.run([binary, 'init', root, str(port), s.group], check=True)
            traces[port] = s.root/f'{port}.sync'
            with traces[port].open('wb') as trace:
                fd = trace.fileno()
                env = dict(os.environ, DYLD_INSERT_LIBRARIES=str(probe),
                           R3_TRACE_FD=str(fd), R3_DELAY_US=str(delay*1000))
                online.nodes[port] = subprocess.Popen(
                    [binary, command, root, str(port), s.group, *args],
                    env=env, pass_fds=(fd,), stdout=subprocess.DEVNULL)
        leader = online.leader(0)
        offsets = {p: path.stat().st_size for p, path in traces.items()}
        assert min(offsets.values()) > 0
        _, start, end, ordered, times, errors = publish_batches(
            leader, batches, store.snapshot if store else lambda: None, acks.__setitem__)
        assert len(acks) == count
        drain = 0
        backlog = None
        if store:
            while store.snapshot()[0]['last'] != count:
                assert time.monotonic()-end < 90
                time.sleep(.005)
            assert len(swaps) == count
            drain = max(0, swaps[count]-end)
            backlog = lag(acks, swaps, end, s.length)
            assert backlog['peak']['events'] <= (320 if mode == 'quorum' else 0)
        final = online.leader(count*5)
        assert s.rpc(final, 'status')['slot'] == count+1
        syncs = {p: len(path.read_bytes())-offsets[p] for p, path in traces.items()}
        assert sum(syncs.values()) >= 2*count, syncs
    finally:
        for port in list(online.nodes):
            proc = online.nodes.pop(port)
            proc.kill()
            peaks.append(s.wait(proc))
            assert proc.returncode == -9
    return dict(ack_eps=round(count*5/(end-start), 1),
                drained_eps=round(count*5/(end-start+drain), 1),
                latency_ms=[round(times[math.ceil(q*count)-1], 2) for q in (.5,.95,.99)],
                lag=backlog, drain_ms=round(drain*1000, 1),
                rss=peaks, errors=dict(errors), syncs=list(syncs.values()),
                leader_changed=leader != final,
                slowest=sorted(ordered, key=lambda row: -row[1])[:5])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--writes', type=int, default=224)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--modes', nargs='+', choices=['local', 'quorum', 'object'],
                        default=['local', 'quorum', 'object'])
    parser.add_argument('--delays', type=int, nargs='+', default=[0, 5, 15])
    args = parser.parse_args()
    if not __debug__ or args.writes < 1 or args.rounds < 2 or args.rounds%2:
        parser.error('enable assertions, use positive writes and even rounds >= 2')
    if any(d < 0 or d >= 1000 for d in args.delays):
        parser.error('use delays from 0 to 999 ms')
    probe = s.HERE/'.context/probe.dylib'
    subprocess.run(['clang', '-dynamiclib', '-O2', s.HERE/'tests/sync_probe.c',
                    '-o', probe], check=True)
    s.length = 16384
    batches = [[]]
    for i in range(args.writes):
        batches[0].append([dict(s.noise(i*5+j), subject=s.name(0)) for j in range(5)])
    for delay in args.delays:
        for mode in args.modes:
            for r in range(args.rounds):
                for name in (['candidate', 'base'] if r%2 else ['base', 'candidate']):
                    with tempfile.TemporaryDirectory(dir=s.HERE/'.context') as tmp:
                        s.root = Path(tmp)
                        with (nullcontext() if mode == 'local' else
                              serve(s.ports[-1]+1, 37+r, 0, 0, 0)) as store:
                            result = trial(getattr(args, name).resolve(), mode,
                                           delay, batches, store, probe)
                        print(json.dumps(dict(mode=mode, delay=delay, build=name, run=r,
                                              writes=args.writes, **result)), flush=True)


if __name__ == '__main__':
    main()

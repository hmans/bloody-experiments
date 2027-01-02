"""Opt-in paired release trials, JSON lines on stdout."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile
import time

from s3_link import serve
from s3_publish import online, publish_batches, s


def trial(binary, mode, batches, store):
    count = sum(map(len, batches))
    subprocess.run([binary, 'init-s3', s.root, s.group, s.url], check=True,
                   stdout=subprocess.DEVNULL)
    peaks = []
    try:
        for port in s.ports:
            online.nodes[port] = subprocess.Popen(
                [binary, mode, s.root/str(port), str(port), s.group, s.url],
                stdout=subprocess.DEVNULL)
        leader = online.leader(0)
        with store.lock, store.link.changed:
            store.link.advance(time.monotonic())
            store.link.shared_bytes = 0
            store.stats.clear()
            store.attempts.clear()
        (head, stats, keys), start, end, ordered, times, errors = publish_batches(
            leader, batches, store.snapshot)
        assert head['last'] == count, head
        final = head
        while final['cleaning'] or (mode == 'r3-compact' and count-final['packed'] > 64):
            assert time.monotonic()-end < 180, final
            time.sleep(.005)
            final, _, keys = store.snapshot()
        drain = time.monotonic()-end if mode == 'r3-compact' else 0
        loose = sum(k.startswith('/slots/') for k in keys)
        assert loose == count-final['packed'], (loose, final)
        packs = sum(k.endswith('.idx') for k in keys)
        assert packs == sum(k.startswith('/packs/') and k.endswith('.seg') for k in keys)
        if mode == 'r3-compact':
            assert packs and final['packed'] and loose <= 64, final
    finally:
        stopped = []
        for port in list(online.nodes):
            proc = online.nodes.pop(port)
            proc.kill()
            if proc.returncode is None:
                peaks.append(s.wait(proc))
            stopped.append(proc.returncode)
    assert stopped == [-9]*3, stopped
    assert max(peaks) < 64, peaks
    return dict(latency=[round(times[math.ceil(q*count)-1], 3) for q in (.5,.95,.99)],
                rate=round(count/(end-start), 2), rss=peaks, leader=leader-s.ports[0],
                packed=head['packed'], backlog=count-head['packed'], loose=loose, packs=packs,
                drain_ms=round(drain*1000), through_drain=count/(end-start+drain),
                errors=dict(errors), storage=dict(stats), samples=[t for _, t in ordered])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('binary', type=Path)
    parser.add_argument('--writes', type=int, default=192)
    parser.add_argument('--seed', type=int, default=37)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--link', nargs=3, type=float, metavar=('MS', 'JITTER', 'MIB_S'),
                        action='append')
    parser.add_argument('--priority', type=int, default=1,
                        help='add a packing case with this weight for non-pack paths')
    args = parser.parse_args()
    profiles = args.link or [(0, 0, 0), (5, 2, 16)]
    if not __debug__ or args.rounds < 2 or args.rounds % 2 or args.writes < 128 or args.writes % 2:
        parser.error('enable assertions, use even rounds and even writes >= 128')
    if not 1 <= args.priority <= 16 or any(
            not (0 <= j <= ms and rate >= 0 and math.isfinite(ms+rate)) for ms,j,rate in profiles):
        parser.error('require 0 <= jitter <= ms, nonnegative bandwidth and priority 1..16')
    batches = [[], []]
    for i in range(args.writes):
        batches[i%2].append([dict(s.noise(i*5+j), subject=s.name(i%2)) for j in range(5)])
    for profile in profiles:
        cases = [('r3', 1), ('r3-compact', 1)]
        if args.priority > 1:
            cases.append(('r3-compact', args.priority))
        # Reverse each pair. With three cases rotate the middle every pair.
        for r in range(args.rounds):
            pivot = (r // 2) % len(cases) if len(cases) == 3 else 0
            order = cases[pivot:] + cases[:pivot]
            for mode, priority in (reversed(order) if r % 2 else order):
                run = dict(link=profile, seed=args.seed+r, mode=mode, priority=priority,
                           writes=args.writes, binary=str(args.binary))
                try:
                    with tempfile.TemporaryDirectory(dir=s.HERE/'.context') as tmp:
                        s.root = Path(tmp)
                        with serve(s.ports[-1]+1, args.seed+r, *profile, priority) as store:
                            result = trial(args.binary, mode, batches, store)
                        # A timed-out PUT can outlive shutdown. Check the actual
                        # suffix only after every handler has joined.
                        head, totals, keys = store.snapshot()
                        loose = sorted(int(k.split('/')[2].split('-')[0])
                                       for k in keys if k.startswith('/slots/'))
                        assert loose == list(range(head['packed']+1, args.writes+1)), loose
                        assert head['last'] == args.writes and not head['cleaning']
                        result['totals'] = dict(totals)
                    print(json.dumps(dict(run, **result)), flush=True)
                except Exception as error:
                    print(json.dumps(dict(run, failure=repr(error))), flush=True)
                    raise


if __name__ == '__main__':
    main()

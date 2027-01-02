"""Opt-in paired release trials with #9 workloads. JSON lines on stdout."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile
import time

from s3_link import serve
from s3_publish import online, publish_batches, s


def lag(acks, swaps, end, size=65536):
    # A later ACK certifies the whole prefix. Count only acknowledged
    # groups. Use actual catalog application times, including lost replies.
    peak = backlog = last = 0
    age = 0
    for slot, stamp in sorted(acks.items(), key=lambda item: item[1]):
        last = max(last, slot)
        while backlog < last and swaps[backlog+1] <= stamp:
            backlog += 1
        peak = max(peak, last-backlog)
    acks = acks.copy()
    for slot in range(last, 0, -1):
        acks[slot] = min(acks[slot], acks.get(slot+1, math.inf))
        age = max(age, swaps[slot]-acks[slot])
    archived = sum(stamp <= end for stamp in swaps.values())

    def row(groups, seconds):
        return dict(events=groups*5, payload_bytes=groups*5*size,
                    oldest_ms=round(seconds*1000, 2))

    return dict(peak=row(peak, age), end=row(last-archived,
                end-acks[archived+1] if archived < last else 0))


def trial(binary, quorum, batches, store):
    init, mode = ('init-quorum', 'r3-quorum') if quorum else ('init-s3', 'r3')
    subprocess.run([binary, init, s.root, s.group, s.url], check=True)
    count = sum(map(len, batches))
    peaks, swaps, acks = [], {}, {}
    apply = store.apply

    def trace(op, path, headers, body):
        result = apply(op, path, headers, body)
        if op == 'PUT' and path == '/r3-head.json' and result[0] == 200:
            swaps[store.head['last']] = time.monotonic()
        return result

    store.apply = trace
    try:
        for port in s.ports:
            online.nodes[port] = subprocess.Popen(
                [binary, mode, s.root/str(port), str(port), s.group, s.url],
                stdout=subprocess.DEVNULL)
        leader = online.leader(0)
        with store.lock:
            store.stats.clear()
            store.attempts.clear()
        _, start, end, _, times, errors = publish_batches(
            leader, batches, store.snapshot, acks.__setitem__)
        while store.snapshot()[0]['last'] != count:
            assert time.monotonic()-end < 90
            time.sleep(.005)
        assert sorted(swaps) == list(range(1, count+1))
        delay = lag(acks, swaps, end)
        assert delay["peak"]["events"] <= (320 if quorum else 0)
    finally:
        for p in list(online.nodes):
            proc = online.nodes.pop(p)
            proc.kill()
            peaks.append(s.wait(proc))
            assert proc.returncode == -9
    assert max(peaks) < 64, peaks
    drain = max(0, swaps[count]-end)
    return dict(ack_eps=round(count*5/(end-start), 1),
                drained_eps=round(count*5/(end-start+drain), 1),
                latency_ms=[round(times[math.ceil(q*count)-1], 2) for q in (.5,.95,.99)],
                lag=delay, drain_ms=round(drain*1000, 1),
                rss=peaks, errors=dict(errors), stats=dict(store.stats))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('binary', type=Path)
    parser.add_argument('--writes', type=int, default=192)
    parser.add_argument('--seed', type=int, default=37)
    parser.add_argument('--rounds', type=int, default=2)
    args = parser.parse_args()
    if not __debug__ or args.writes < 2 or args.writes%2 or args.rounds < 2 or args.rounds%2:
        parser.error("enable assertions and use even writes and rounds >= 2")
    batches = [[], []]
    for i in range(args.writes):
        batches[i%2].append([dict(s.noise(i*5+j), subject=s.name(i%2)) for j in range(5)])
    for profile in [(0, 0, 0), (5, 2, 16)]:
        for r in range(args.rounds):
            for quorum in ([True, False] if r%2 else [False, True]):
                with tempfile.TemporaryDirectory(dir=s.HERE/'.context') as tmp:
                    s.root = Path(tmp)
                    with serve(s.ports[-1]+1, args.seed+r, *profile) as store:
                        result = trial(args.binary, quorum, batches, store)
                    assert len(store.objects) == args.writes+1
                    print(json.dumps(dict(link=profile, seed=args.seed+r, quorum=quorum,
                                          writes=args.writes, **result)), flush=True)


if __name__ == '__main__':
    main()

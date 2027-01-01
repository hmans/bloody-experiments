# R3 publishing on loopback

Three local processes share one host and disk. Each run starts empty.
Each of 65,536 commits carries one 128-byte payload. Each outstanding
request has an independent subject and uses the last acknowledged revision.
The Python driver checks replay after timing. All measured requests succeeded.
These are single runs. Latency includes client work through decoding each
reply, including window encoding. Connections open before each persistent
publisher starts its first window. Throughput also includes session setup.

| Transport | Connections × window | Commits/s | Commits/slot | Median ms | p99 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fresh TCP per commit | 128 × 1 | 5,575 | 98.70 | 20.27 | 47.61 |
| Persistent | 128 × 1 | 5,316 | 87.26 | 20.57 | 58.05 |
| Persistent | 1 × 128 | 7,372 | 128.00 | 14.48 | 50.51 |
| Persistent | 1 × 512 | 20,350 | 508.03 | 21.39 | 63.86 |
| Persistent, one follower down | 1 × 512 | 28,943 | 508.03 | 15.68 | 44.68 |

The matched runs used the same server binary before the queued-frame
timeout correction. See one-shot, persistent
and one follower down. The last case still needs two durable
votes and has no spare voter. Disk contention and client scheduling can
affect these numbers. Do not extrapolate to independent hosts.

In a separate sweep, 1 × 256 reached 11,392/s at 16.43 ms
median and 74.12 ms p99. The 1 × 512 case reached 20,615/s at 21.66 ms
median and 53.48 ms p99. Sending 1,024 requests via raw TCP exceeded the
Blood helper window. Throughput fell to 16,550/s and p99 rose to 248.50 ms.
The server admits at most 512 requests per slot.

From the repository root, after building the binaries, run each command
separately. The tests use the same local ports.

```sh
cd tests
python3 -B -c 'from group_bench import t, measure; t.run(lambda c: measure(c,128,512))'
```

```sh
python3 -B tests/pipeline_bench.py 128x1 1x128 1x512 --events 65536
```

```sh
python3 -B tests/pipeline_bench.py 1x512 --events 65536 --degraded
```

## After the timeout fix

The 512-request repeat reached 21,004 commits/s for 65,536
events with a 21.24 ms median and 56.16 ms p99. In shorter runs,
a single persistent connection with windows of 1, 8 and 32 reached 72, 615
and 2,245 commits/s respectively. Medians were 12.95, 12.48 and 13.65 ms.

The updated integration tests include the large request queue,
a half-close, stalled output and leader loss. The queue test does not
guarantee that a complete frame waited longer than two seconds.

# Bloodflow measurements

Blood 0.0.30 on macOS arm64, local TCP, one broker thread. Each benchmark
uses one Python process to send a bounded block and read the complete
expected wire output. Timing includes delivery and byte verification.
Final PING barriers check for extra data outside the timer. These are
closed-loop measurements. Scheduling, socket buffers and client work
affect the result. There is no persistence, replication or disk sync.

## Sustained 128-byte messages

One publisher, one subscriber, one subject. The route cache can reuse the
first match for consecutive publications in the same socket read.
Each fresh broker warms up for at least one second, then runs three samples
of 58,425,344 messages each. The table shows the median and range of three
process medians in millions of messages per second. The release executable
ran first in each pair. The results vary enough that a precise speed
difference between compiler settings would be misleading.

| Build | Bytes | Median M/s | Range M/s |
| --- | ---: | ---: | ---: |
| Release | 286,072 | 20.36 | 18.19–20.84 |
| Release with size optimization and full LTO | 170,014 | 17.27 | 10.52–18.05 |

## Other workloads

Short release runs use three warm-up blocks (ten for fan-in) and the
median of three samples in one process. The fan-in client sends to eight
sockets in turn. The separate concurrent test uses eight sender threads
and checks per-publisher ordering. The rotating case cycles ten subjects
through one wildcard subscription. Each queue publication goes to one worker.

| Payload | Workload | Publications/s | Deliveries/s |
| ---: | --- | ---: | ---: |
| 16 B | One subject | 41,522,195 | 41,522,195 |
| 128 B | Rotating subjects | 7,734,638 | 7,734,638 |
| 128 B | Eight subscribers | 3,163,952 | 25,311,616 |
| 128 B | Four queue workers | 10,287,808 | 10,287,808 |
| 128 B | Eight publisher connections | 9,562,367 | 9,562,367 |
| 1 KiB | One subject | 3,340,162 | 3,340,162 |
| 16 KiB | One subject | 212,069 | 212,069 |
| 64 KiB | One subject | 46,133 | 46,133 |

The separate RPC runs used three fresh release processes,
one second of warm-up each, then 1,000 sequential 128-byte requests per
process. Median round trips ranged from 40.8 to 42.7 µs and p99 from 73.1
to 92.8 µs. One Python thread acts as both requester and responder.
Tail latency varies. The shorter release suite recorded 1.20 ms p99.
These tests do not measure RPC latency under concurrent publish load.

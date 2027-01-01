# R3 group commit measurements

All clients and all three Blood servers used one Apple Silicon host, shared
physical storage and loopback TCP. Each publisher waited for a reply before
opening its next connection. Each commit carried one 128-byte payload on
an independent subject. All runs checked ordered replay and member heads.
Latency includes connection setup. Throughput excludes cluster startup and
the replay check. Each cell represents one run.

## Same request count before and after

Each row uses 256 requests per build. This measures a short burst at high concurrency.

| Publishers | Before, commits/s | Grouped, commits/s | Before median, ms | Grouped median, ms |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 76 | 79 | 12.16 | 11.98 |
| 4 | 81 | 347 | 47.00 | 11.79 |
| 8 | 75 | 733 | 101.90 | 11.62 |
| 16 | 76 | 1,327 | 209.13 | 12.02 |
| 32 | 76 | 2,064 | 427.25 | 14.39 |
| 64 | 77 | 3,127 | 838.59 | 15.69 |
| 128 | 78 | 4,345 | 1,615.47 | 26.81 |

## Longer grouped runs

| Publishers | Commits | Commits/s | Mean group | p50 ms | p95 ms | p99 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 8,192 | 3,544 | 58.94 | 15.81 | 30.34 | 45.68 |
| 128 | 16,384 | 6,217 | 108.50 | 18.27 | 35.22 | 42.32 |
| 64 | 65,536 | 3,008 | 55.87 | 18.15 | 39.03 | 53.29 |
| 128 | 65,536 | 4,474 | 88.92 | 26.32 | 47.25 | 71.96 |

To repeat the last two rows from the repository root, use the built binaries.

```sh
cd tests
python3 -B -c 'from group_bench import t, measure; t.run(lambda c: measure(c,64,1024)); t.run(lambda c: measure(c,128,512))'
```

See [the cluster guide](../../docs/R3.md) for all other commands and durability
rules.

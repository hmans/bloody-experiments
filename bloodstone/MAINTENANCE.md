# Background maintenance at 10 million streams

On this host, background publication every 8,192 events kept median
throughput close to the disabled runs. It did **not** eliminate stalls.
One delayed run reached 216 ms p99. Keep an explicit shutdown budget
and measure lag on the target disk.

## Overflow-enabled writer measurements

Each row summarizes three release trials of 16,384 durable commits.
Rates, p50, p99 and journal sync counts are medians of trial statistics.
Max is the **worst individual request** across the three trials.
Each group performed one real stable journal sync.

| Journal | Maintenance | Commits/s (range) | p50 ms | p99 ms (range) | Max ms | Syncs |
|---|---|---:|---:|---:|---:|---:|
| Local | Off | 6,453 (4,260–6,752) | 4.92 | 76.03 (51.68–109.79) | 410.12 | 257 |
| Local | 8,192 | 6,496 (6,314–7,151) | 4.99 | 61.49 (56.26–68.81) | 97.40 | 258 |
| +20 ms | Off | 1,848 (1,713–1,892) | 29.37 | 91.22 (78.94–121.72) | 193.96 | 261 |
| +20 ms | 8,192 | 1,810 (1,604–1,895) | 29.21 | 90.03 (72.51–215.92) | 318.24 | 263 |

Peak process RSS for the combined 12-case writer process was **48.95 MiB**,
15.05 MiB below 64 MiB. The spread precludes a speedup claim. All cases
use a 64-slot, 8 MiB queue with one outstanding request per writer.
Payloads are 64 bytes. Large caller-owned buffers, large returned
histories or many blocked producers can exceed 64 MiB. For example,
64 producers preparing 1 MiB each already consume the target before
admission. Use paged history and bound callers separately.

### Work outside the latency samples

- All six enabled trials finished one publication while serving and a
  second by shutdown. No requests for publication were replaced in
  these runs. Each publication synced pages, the checkpoint file and
  the directory. These syncs are additional to the table.
- Local maximum lag after a write was 8,448 events. At the end of
  serving, 8,188–8,192 events remained. Final drain took 70.5–95.5 ms.
  Median throughput including thread joins and drain was 6,259/s.
- With added delay, maximum lag was 8,484. End lag was 8,156–8,192.
  Drain took 50.1–113.2 ms. Median including drain was 1,798/s.
  Every enabled drain reached zero lag.
- Before **each** trial, start the worker, audit pages and publish
  through the current end. This also catches up prior disabled trials.
  Stop it before timing disabled trials. This setup took 1.015 s the
  first time and 78–216 ms thereafter. It is separate from open time
  and foreground latency. A first build or migration can take minutes.
  These are steady-state measurements. They do not measure writer
  contention during a full build.
- Fast reopen after the last drain took 12 ms. Verification peaked at
  44.20 MiB. It checked the seed, revision, order, payload and duplicate
  receipt for all 589,824 concurrent updates across 2,304 streams from
  all three series. Each bucket had index coverage. Full 257-event
  loads measured 0.632/2.929 ms p50/p99. Separate 4,096-sample sets
  measured 0.138/0.445 ms for old single-event streams, 0.00042/0.00113
  ms for misses and 1.267/12.859 ms for streams with 1 MB updates.

## Sustained overflow

Create two new IDs with equal BST1 bucket numbers. Append the quiet ID
first. Append consecutive room events, checkpoint, then load both
histories 32 times at each depth. Check exact payloads, revisions and
positions. The room column includes its initial event. Times are warm
p50/p99 in ms. At 32 samples the nearest-rank p99 is the maximum.

| Updates | Full room | Quiet neighbor |
|---:|---:|---:|
| 16 | 0.033 / 0.161 | 0.014 / 0.077 |
| 512 | 0.609 / 0.940 | 0.018 / 0.071 |
| 4,096 | 5.252 / 7.524 | 0.053 / 0.166 |
| 4,096 after reopen | 5.086 / 6.061 | 0.049 / 0.307 |

This new-room run used overflow from the start and peaked at 41.69 MiB.
On the original room, the earlier fallback implementation measured
3.680/5.251 ms for the quiet neighbor after restart. On **the same
journal**, migration to overflow measured 0.046/0.118 ms after restart.
Whole-room median was 5.041 ms before and 4.812 ms after. A quiet
neighbor can still require one read per overflow block. A full history
still reads each matching frame.

The final cursor refinement resumes at the last verified block for
alternating rooms. It leaves the writer path unchanged. Repeating both
4,096-update checks in fresh processes with that change gave room
medians of 4.777 and 4.800 ms, neighbor medians of 0.035 and 0.029 ms,
neighbor maxima of 0.778 and 0.800 ms, and peak RSS of 37.11 MiB.
Unit tests also cover 640 alternating writes with two interleaved
overflow chains, block reuse after interruption and CRC fallback.

## Fixture, builds and limits

Apple M4 Max, macOS 27.3.1, APFS, Blood 0.0.30 release. Start with
98 GiB free and keep at least 48 GiB free. Use the [scale fixture](SCALE.md)
with 10 million distinct aggregates and 41,306,666,670 dense bytes.
Another 60,000 valid BST1 updates with zero payloads and punched holes
take the journal to 101,314,526,670 logical bytes, 41,955,540,992 allocated.
This measures neither dense 100 GB I/O nor ingestion. After the runs
the journal was 101,433,923,514 bytes. The checkpoint occupied
35,127,392 logical bytes and pages 278,002,224 bytes, including
9,566,768 beyond the base layout. A rebuild needs space for both files
and their temporary replacements.

1. The preceding synchronous build fully validated the fixture in
   169.365 s and checkpointed in 28 ms at 45.97 MiB peak. The first
   background build created missing pages in 108.524 s at 40.89 MiB.
2. Before overflow support, trials with 2,048-event publication showed
   a local p99 increase from 33.60 to 58.97 ms and median throughput
   from 9,038 to 7,915/s. Delayed p99 rose from 59.63 to 73.37 ms.
   Peak RSS was 52.67 MiB. Widening to 8,192 events reduced publication
   frequency from eight to two per trial, with more recovery lag.
   That series peaked at 50.52 MiB and gave delayed medians of
   1,937/s both ways. These are exploratory results from older code.
3. Reuse the same journal. The worker replaced the legacy overflow
   sentinels in 113.639 s at 40.25 MiB peak. Repeat the 8,192-event
   comparison on untouched IDs with overflow enabled, then add a
   second new room. The main table and sustained overflow measurements
   use this build, before the final read-cursor refinement.

The [driver](../cli/stonehistory.blood) uses 64 native producers and
one owner. Each producer updates its own seeded stream 256 times. Reverse
the order of enabled and disabled runs in round two. Time each submit
through its reply, including admission, queue and sync. Use nearest-rank
percentiles. Measure throughput from releasing the start gate through
service return. Add 20 ms **only** before each real stable journal sync.
Page and checkpoint syncs remain local. Measure peak RSS with wait4,
including the driver and timing vectors. OS file cache is separate.
Cache state, local load and storage variation matter.

Run locally on macOS with the [workspace prerequisites](README.md#try-it).
The scale command requires at least 90 GiB free and removes its temporary
directory. It exercises all series on the current code. To reproduce the
earlier fallback comparison use the reported historical observations.
Neither script runs in CI.

```sh
python3 bloodstone/maintenance.py
python3 bloodstone/scale.py --maintenance
```

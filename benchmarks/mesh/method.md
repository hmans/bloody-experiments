Apple M4 Max, 14 cores, macOS loopback. Three processes per cluster on one machine. Stock combined Bloodstream with R3 running idle, or nats-server 2.14.3 with the system account disabled to isolate data counts. No authentication, TLS or persistence for the traffic. CPU is summed broker user and kernel time in cores, measured via macOS task counters. Memory is the highest sampled sum of resident sizes every 25 ms. Includes the idle R3 service and excludes the driver. Brokers stay up across cases in each repetition, so memory includes retained allocations.

Each of 32 native publisher threads on A sends 128-byte payloads to its own subscriber thread. Each subscriber has 1–64 disjoint exact subscriptions. Each sender cycles through its slice in order, or repeats its first subject in the hot control. Each batch has 64 messages with two batches outstanding per publisher. Each publication should reach one subscriber. The split case places 16 subscribers each on B and C. The driver validates headers, subscription IDs, order, counts, payload padding and end markers. Each link counter from A includes one end marker per publisher. No-interest links must show zero data. Interest is checked before starting. NATS uses routez and Bloodflow uses opcode 16.

The rate includes drain time. Delivery p99 measures each message from stamping its batch before send to the read containing its last byte, with 1 µs bins capped at 200.001 ms. At full load this includes queueing under different offered rates. The paced runs stagger batches at a common aggregate target. Short tests measure the whole local setup including scheduling. Median of three separate cluster launches, with ranges, 350 ms warm-up and 1.65 s timed per case. All samples retained, including a period of host contention overlapping driver compilation.

For churn, A keeps publishing to 2,048 subjects on B. C replaces a set of 32 additional subscriptions up to 100 times/s for three seconds per run after a 400 ms static warm-up. A probes the last new subject immediately and retries at approximately 1 ms until delivery. Probe time includes scheduling, propagation and data delivery. Only the last subject is probed. After withdrawal and observed zero interest, A probes all previous sentinel subjects and checks no new frames were forwarded. Background probes are excluded from throughput and included in CPU. These transient messages have no retry guarantee from the broker.

Run from this directory with nine free ports starting at GEORDI_PORT + 1 and the existing ../../bin/bloodstream-server.

```sh
for src in load paced; do clang++ -O3 -std=c++17 -pthread "$src.cc" -o "$src"; done
python3 -Bu trials.py > raw.csv
python3 -Bu churn.py > churn.csv
python3 -Bu paced.py > paced.csv
python3 -Bu longer.py > longer.csv
python3 -B report.py
```

The separate four-second retest repeats A → B with all 2,048 subjects active. Values of 200.001 ms indicate overflow at 200 ms. The high-load ranges are large, so use the fixed-rate cases for efficiency comparisons. Route checks use aggregate per-peer counts plus per-subscriber sequence validation. A → B or C means disjoint interest, one delivery per publication. The 32-hot control uses the same 2,048 subscriptions with one active subject per lane.

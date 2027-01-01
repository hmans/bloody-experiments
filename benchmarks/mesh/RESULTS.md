# Bloodflow and NATS Core on a three-node mesh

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


## Full load

[Raw samples](raw.csv)

| Traffic | Broker | Deliveries/s | Range | CPU cores | MiB | p99 ms | p99 range ms |
|---|---|---:|---:|---:|---:|---:|---:|
| A → B 32 | flow | 6,599,027 | 3,625,604–6,738,443 | 1.53 | 15.5 | 1.014 | 0.820–9.485 |
| A → B 32 | nats | 1,448,225 | 1,137,911–1,786,573 | 4.78 | 97.3 | 12.232 | 4.101–16.008 |
| A → B 2048 (32 hot) | flow | 6,211,903 | 3,272,021–6,383,421 | 1.94 | 15.3 | 0.902 | 0.780–6.866 |
| A → B 2048 (32 hot) | nats | 1,743,733 | 1,654,726–1,786,087 | 5.96 | 80.6 | 4.480 | 4.199–5.757 |
| A → B 256 | flow | 1,108,311 | 1,077,009–1,119,456 | 1.95 | 14.3 | 5.001 | 4.474–6.279 |
| A → B 256 | nats | 1,620,710 | 1,580,898–1,653,690 | 5.83 | 79.1 | 4.940 | 4.356–5.059 |
| A → B 1024 | flow | 267,728 | 125,458–309,756 | 1.71 | 13.2 | 81.211 | 18.570–193.162 |
| A → B 1024 | nats | 1,691,306 | 1,644,939–1,722,974 | 5.91 | 76.9 | 4.535 | 4.272–5.375 |
| A → B 2048 | flow | 72,531 | 43,115–163,950 | 0.94 | 12.9 | 200.001 | 27.761–200.001 |
| A → B 2048 | nats | 1,642,789 | 1,580,009–1,780,541 | 5.98 | 82.5 | 4.201 | 4.133–8.006 |
| A → A 2048 | flow | 159,311 | 71,555–164,892 | 1.00 | 15.5 | 35.291 | 35.277–177.208 |
| A → A 2048 | nats | 4,655,121 | 3,526,035–4,915,257 | 5.09 | 129.8 | 4.227 | 3.479–7.889 |
| A → B or C 2048 | flow | 155,671 | 112,976–168,259 | 1.96 | 17.3 | 33.832 | 28.531–140.613 |
| A → B or C 2048 | nats | 2,507,818 | 1,565,316–2,564,320 | 6.29 | 136.6 | 4.210 | 3.882–26.641 |

## 100,000 scheduled deliveries per second

[Raw samples](paced.csv)

| Traffic | Broker | Deliveries/s | Range | CPU cores | MiB | p99 ms | p99 range ms |
|---|---|---:|---:|---:|---:|---:|---:|
| A → B 2048 | flow | 99,827 | 99,686–99,859 | 1.24 | 12.7 | 8.348 | 5.512–12.248 |
| A → B 2048 | nats | 99,882 | 99,800–99,923 | 0.32 | 76.9 | 1.375 | 0.672–2.919 |
| A → B or C 2048 | flow | 99,861 | 99,755–99,911 | 1.26 | 12.2 | 7.146 | 6.553–7.780 |
| A → B or C 2048 | nats | 99,849 | 99,815–100,011 | 0.32 | 79.2 | 2.158 | 1.997–3.347 |

## Four second check at full load

[Raw samples](longer.csv)

| Traffic | Broker | Deliveries/s | Range | CPU cores | MiB | p99 ms | p99 range ms |
|---|---|---:|---:|---:|---:|---:|---:|
| A → B 2048 | flow | 142,567 | 122,633–147,845 | 1.80 | 14.1 | 76.456 | 54.592–93.164 |
| A → B 2048 | nats | 1,361,278 | 1,184,706–1,608,094 | 3.42 | 86.2 | 7.942 | 6.310–10.927 |

## Changing interest under full load

[Raw samples](churn.csv)

| Traffic | Broker | Deliveries/s | Range | CPU cores | MiB | p99 ms | p99 range ms |
|---|---|---:|---:|---:|---:|---:|---:|
| A → B 2048 | flow | 118,599 | 94,247–160,945 | 1.58 | 13.0 | 192.658 | 30.211–200.001 |
| A → B 2048 | nats | 1,193,254 | 588,252–1,269,026 | 3.94 | 83.4 | 12.393 | 10.283–42.912 |

flow completed 553 changes across three runs. Median of per-run median and p99 probe times was 10.576 and 54.253 ms.
nats completed 804 changes across three runs. Median of per-run median and p99 probe times was 2.640 and 12.324 ms.

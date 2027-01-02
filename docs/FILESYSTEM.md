# Filesystem R3

Run [three local voters](R3.md) with one private directory each and no
bucket argument. The only network dependency for replication is the other
voters. Each voter stores the full history. A majority of stable accepts
still determines a local commit. The [object and quorum policies](DURABILITY.md)
keep their existing publication rules. R1 and application projections have
separate memory requirements.

## Storage and recovery

* Local and S3 packs use the same independent gzip members, one per slot.
  Each contains the previous member checksum and a framed batch. A directory
  links to the previous directory and records member lengths, record counts,
  checksums and the last position of each subject in the pack. CRC32C
  detects accidental damage. It does not authenticate writers.
* A local voter accumulates one open pack backed by the stable vote journal.
  The shared pack limits are 2 MiB compressed, 1,024 slots and a 1 MiB
  subject metadata budget. Normal local checkpoints stagger every 64
  slots. Journal rotation can seal earlier. The writer syncs
  `LAST-BODYCRC.seg`, syncs `LAST-DIRCRC.idx`, then atomically replaces
  `manifest.json` with a checksummed v5 catalog. Journal replacement
  follows publication. Orphan files have no authority. There is no
  automatic garbage collection.
* Startup follows the directory chain backwards, verifies every compressed
  local body and rebuilds two disposable files. This costs a sequential
  read of each pack plus index work. It does not inflate historical
  batches except to check journal overlap. The journal completes the
  suffix. An open accept beyond the committed prefix stays open.
  A damaged referenced pack or invalid complete journal frame stops
  startup. A failed page read returns unavailable. Peer repair fills
  missing slots on an intact voter. It does not reconstruct a lost
  voter identity or heal arbitrary disk corruption.
* `slots.idx` uses 44 bytes per slot. Replay binary searches by sequence
  and reads the requested ranges. Repair uses the same reader and
  preserves batch boundaries even if two voters sealed at different
  slots. `subjects.idx` uses 292 bytes per distinct subject. At most
  16,384 chain roots stay resident. Exact expectations walk a collision
  chain. The global filter uses the record count. Other wildcard
  expectations scan disk rows in chunks of 256 and can delay voting.

## Upgrade and rollback

1. Stop writers and all three voters. Record the ordered membership,
   directory-to-port mapping and last acknowledged sequence. Back up
   **all three complete directories together**, including their manifests,
   voter journals, WALs and segments. Allow space for both histories,
   disposable indexes and temporary files.
2. With the new binary, use the following template once per stopped voter.
   The command acquires the writer lock and runs normal recovery. It can
   migrate the directory, publish checkpoints and rotate the journal.
   It then reads every committed group, checks subject revisions and
   emits totals and a rolling checksum. An outstanding accept may require
   an election, so offline heads can differ.

```bash
bin/bloodstream-server verify-local DIRECTORY PORT A,B,C
```

3. Recovery reads a v2 manifest, converts one old block or WAL frame at a
   time and validates the journal before publishing v5. It leaves the old
   segments and WAL in place. The old manifest is replaced. A crash before
   publication permits a retry from the original files. After publication,
   retry with the new binary. The legacy JSON manifest itself still has to
   fit in memory during conversion.
4. Start all three with the same new version, original ports and directory
   assignments. Never run `init` on a replacement disk. Check the elected
   leader, wait for the heads to agree and verify acknowledged history
   before admitting writes.
5. For rollback **before the new group starts**, stop all tools and restore
   the complete offline backup of all three directories with the old
   binaries. Older builds can reject the manifest or the binary journal. Never mix snapshots or
   restore one voter in isolation. After the new group resumes, rolling back
   can lose commits or ballot promises. Fix forward and preserve the disks.

## Reproduce the scale test

This is an opt-in macOS loopback experiment. Run the repository setup,
then build a release server and install the two client-only dependencies.
Use a scratch filesystem with room for four compressed copies plus indexes
and at least 10 GiB of spare space. The script reuses a completed fixture.

```sh
set -eu
export PATH="$PWD/.context/.blood/bin:$PWD/.venv/bin:$PATH"
mkdir -p .context/tmp
export TMPDIR="$PWD/.context/tmp"
(cd bloodychat/ui && npm run build)
blood build bloodstreamcli.server.main --release -o .context/reviewed
python -m pip install google-crc32c orjson
python -u tests/local_scale.py .context/reviewed --fixture .context/large --verify --tcp
```

For matched smaller trials and a real upgrade, build the merged PR #11
server in an empty scratch directory using the same generated assets.

```sh
set -eu
export PATH="$PWD/.context/.blood/bin:$PWD/.venv/bin:$PATH"
mkdir .context/pr11-src
git archive 6080b6d | tar -xf - -C .context/pr11-src
cp bloodychat/assets.blood .context/pr11-src/bloodychat/
(cd .context/pr11-src && blood build bloodstreamcli.server.main --release -o ../pr11)
python -u tests/local_scale.py .context/pr11
python -u tests/local_scale.py .context/reviewed
python -u tests/local_scale.py .context/pr11 --upgrade .context/reviewed
```

## Workload

The generator writes **100,000,000,000 logical payload bytes** directly
in the production disk format. There are 200,000 slots of eight 62,500-byte
records and 100,000 rotating subjects. Each payload starts with its
zero-based record number and uses repeated padding. Each subject occurs
16 times. The 1,563 bodies total 513,495,401 bytes. Their directories total
32,837,512 bytes. APFS allocated 556,396,544 bytes for these files on the
source fixture. Each voter rebuilds another 38,000,000 bytes of indexes.
The test copies immutable history into each directory and installs a separate
identity and snapshot for each voter.

The generator independently calculates a rolling CRC32C over the previous
little-endian digest (initially zero) and each JSON batch. The offline
verifier reads, decodes and re-encodes each group through the production
repair reader and checks every subject's last position. The public TCP
test keeps up to four one-shot replay calls outstanding against one leader.
It checks each response head and each record's sequence, subject and
entire payload in order and discards the page. After a transport error
or short frame it discards outstanding requests and retries the same
sequence, with ten retries total. Complete invalid replies fail immediately.
Additional probes cover
the beginning, middle of a group, pack boundaries, tail and 64 seeded
random positions. Pipelined compare-and-append conflicts verify every
subject revision before and after restart.

Each trial also **ingests 102,500,000 bytes through client TCP commits**.
After the first 133 groups the harness kills all processes without a clean
shutdown. It restarts, checks every real write, commits one group and kills
the leader. The surviving pair commits 70 more groups. The old leader
restarts and catches up across multiple repair rounds. The harness kills
the replacement leader, rechecks all ingested records and commits one more
group. Smaller trials start empty and use exactly this client workload.

The 64 MiB criterion applies to each release voter in this workload.
It is not a configured memory limit. OS lifetime peak RSS includes startup
and excludes the kernel file cache, generator, clients, offline verifier
and other processes. All three voters share a host and filesystem. The
test does not measure a 100 GB physical disk scan, sustained ingestion
of 100 GB, incompressible data, a cold OS cache or many simultaneous
large publishers. Legacy conversion and arbitrary client concurrency
can require more memory.

## Measurements

Apple M4 Max, macOS 27.3.1, APFS, Blood 0.0.30 release build. All voters
were separate native processes on loopback. The harness kills each process
with SIGKILL and collects its high-water RSS with `wait4` (bytes on macOS).
Times are wall-clock observations. Other tests ran concurrently. These
are functional scale checks, not isolated latency comparisons.

The reviewed build read the entire fixture with `verify-local` in 79.48 s
and peaked at 7.11 MiB (`/usr/bin/time -l`, 7,454,720 bytes). It returned
1,600,000 records, 100,000 subjects, 100,000,000,000 payload bytes and
digest 1196545551, matching the independently generated value. The offline
run used a separate copy. The TCP trial used three fresh voter directories.
All generated bodies and directories were read-only.

A first complete TCP pass took 266.74 s. After review, history opens
changed to read-only. One repeat stopped with an incomplete response
after 80 GB. That run does not count as complete. The server bounds
response writes to 100 ms. The precise cause of the short frame was
not established. The client now requests a 512 KiB socket receive buffer
and checks frame length before decoding.

The final reviewed release passed the entire public TCP replay in
**236.105 s**, with no retries across 200,000 pages. All 100,000 exact
revision checks passed in 3.78 s initially and 3.91 s after restart.
The following peaks include the full lifetimes of the processes in
that run, in membership order. Every peak was below 64 MiB.

| Process lifetime | Voter 1 MiB | Voter 2 MiB | Voter 3 MiB |
| --- | ---: | ---: | ---: |
| Startup, full replay, probes and first 133 commits | 11.78 | 13.19 | 12.63 |
| Crash recovery through respective exit | 13.97 | 17.69 | 11.97 |
| Rejoin, peer repair, second election and writes | 12.95 | — | — |

Time from process launches to one leader and matching heads was 5.77 s
initially and 6.63 s after the crash. The two elections took 0.84 and
0.63 s to reach matching heads. The returning voter took 4.87 s to
restart and catch up. The first 66.5 MB client ingest took 3.02 s.
The three voters' journals measured 2,502,135 / 6,505,415 / 3,502,955 bytes at the first
crash. All three restarted at 1,601,056 records and the election
recovered the last eight acknowledged records before writes resumed.
The largest voter peak was 17.69 MiB. Two additional runs on the same
build with sampled TCP replay peaked at 18.11 and 18.13 MiB. Voter files after the second
failover ranged from 587,055,698 to 591,548,667 bytes including indexes
and journals.

For the smaller comparison, all 1,640 records (102.5 MB decimal) came
through TCP. The columns give process peaks in MiB by membership order.
The first leader was voter 1. Its return started a separate process.

| Release build | First boot and 66.5 MB ingest, voters 1 / 2 / 3 | Restart through failovers, voters 1 / 2 / 3 | Voter 1 rejoin |
| --- | --- | --- | --- |
| PR #11, 6080b6d | 232.55 / 208.48 / 226.59 | 169.63 / 304.91 / 259.77 | 262.08 |
| Filesystem packs | 10.94 / 11.47 / 11.53 | 16.42 / 23.02 / 20.50 | 11.33 |

A separate PR #11 upgrade trial killed all three old processes after
66.5 MB, made legacy segments and WALs read-only, then ran recovery and
the remaining workload with the new binary. The three new processes
peaked at 42.23 / 43.14 / 34.78 MiB. An earlier implementation reached
86.97 MiB in an upgrade trial. The converter now streams individual
legacy WAL frames. Very large v2 manifests remain a migration risk.

## Other checks

* Blood check, lint and 41 tests, plus 1,000 deterministic R3 simulation
  seeds. CutCrash 193 leaves a complete zero-filled frame and startup
  refuses it. Seed 194 recovers the open accept. Tests also cover orphan
  packs, overlapping journals, corrupt bodies, directories and manifests,
  disposable index rebuild and interrupted migration.
* The local integration suite (`./verify.sh`) exercised BloodyChat,
  routing, client grouping, failover, S3 object durability and browser
  recovery. The opt-in `tests/quorum_test.py` covered publication outages,
  ring saturation, damage, election and repair. `tests/s3_packs.py --writes 100`
  packed and restored 1,300 records and verified every replayed value.
  Object tests used loopback stores.
* `tests/voter_upgrade.py` used the PR #10 R3V2 server and exercised all
  three policies across upgrade, another restart and continued writes.
  The scale test is separate from CI.

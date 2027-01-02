#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
out="$PWD/.context/journal"
export PATH="$PWD/.context/.blood/bin:$PATH"
mkdir -p "$out"
# Stage a fresh private workspace. Never leave stale package sources in a build.
src=$(mktemp -d "$out/src.XXXXXXXX")
trap 'rm -rf "$src"' EXIT
# This experiment instruments the private JSON reader and writer at #15.
# Pin both sides, including the fixture server, even after product upgrades.
base=b0a95f7821222707ebe7f22a14f4e9f57580bd88
git archive "$base" workspace.blood package.lock bloodstream bloodflow cli/package.blood cli/server.blood > "$src/base.tar"
tar -xf "$src/base.tar" -C "$src"
cp "$src/bloodstream/votes.blood" "$src/original"
sed -i "" 's/, "bloodychat", "cli"//' "$src/workspace.blood"
cp benchmarks/journal/journal.blood benchmarks/journal/binary.blood "$src/bloodstream/"
# Stop at generation boundaries instead of timing a replacement as an append.
python3 - "$src/bloodstream/votes.blood" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
rotation = "        rotate_votes(mut b)?\n        return"
assert s.count(rotation) == 1
start = s.index("priv fn persist(")
end = s.index("priv fn advance_vote(", start)
writer = s[start:end].replace("fn persist(", "fn persist_once(")
assert rotation in writer
with p.with_name("journal.blood").open("a") as out:
    out.write("\n" + writer.replace(rotation, "        fail wire_error()"))
# Guard hostile JSON arithmetic only in the staged benchmark.
anchor = "if next.promised < vote.promised"
slot = "v.slot = delta.through+1"
assert s.count(anchor) == s.count(slot) == 1
p.write_text(s.replace(anchor, "if next.base > std.u64.MAX-next.suffix.len() || next.promised < vote.promised")
              .replace(slot, "if delta.through==std.u64.MAX { fail Corrupt {} }\n        " + slot))
PY
if [ "${1:-}" = --costs ]; then
    python3 benchmarks/journal/costs.py "$src"
    exit
fi
(cd "$src" && blood build bloodstream.main --release -o "$out/blood")
# Keep the server and package tests on the original reader.
cp "$src/bloodstream/votes.blood" "$src/guarded"
cp "$src/original" "$src/bloodstream/votes.blood"
if [ "${1:-}" = --test ]; then
    (cd "$src" && blood check && blood test)
fi
if [ "${1:-}" = --test ] || [ "${1:-}" = --recovery ]; then
    sed -i "" 's/"bloodflow"/"bloodflow", "cli"/' "$src/workspace.blood"
    (cd "$src" && blood build bloodstreamcli.server.main -o "$out/server")
fi
cd benchmarks/journal
mise x odin@dev-2026-11a -- odin build odin -o:speed -microarch:native -out:"$out/odin"
go build -o "$out/go" .
cargo build --locked --release --target-dir "$out/target"
cp "$out/target/release/journal" "$out/rust"
cc -dynamiclib -o "$out/probe.dylib" probe.c
if [ "${1:-}" = --recovery ]; then
    cc -dynamiclib -o "$out/alloc.dylib" alloc.c
    sed -i "" 's/, "cli"//' "$src/workspace.blood"
    cp "$src/guarded" "$src/bloodstream/votes.blood"
    python3 instrument.py "$src/bloodstream"
    (cd "$src" && blood build bloodstream.main --release -o "$out/blood-profile")
    for mode in default decode encode both; do
        suffix="-$mode"
        flags="-X main.codec=$mode"
        features="$mode"
        case "$mode" in
            default) suffix="" flags="" features="" ;;
            both) features="decode,encode" ;;
        esac
        for profile in plain profile; do
            tags=""
            if [ "$mode" != default ]; then tags=sonic; fi
            if [ "$profile" = profile ]; then
                tags="$tags profile"
                suffix="$suffix-profile"
                features="$features profile"
            elif [ "$mode" = default ]; then
                continue
            fi
            go build -tags "$tags" -ldflags "$flags" -o "$out/go$suffix" .
            cargo build --locked --release --features "$features" --target-dir "$out/target"
            cp "$out/target/release/journal" "$out/rust$suffix"
        done
    done
fi

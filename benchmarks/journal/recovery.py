"""One production file per case, shared by every replay process."""
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import random
import re
import struct
import subprocess
import sys
import tempfile

from check import check, frame
from run import CASES, LANGS, OUT, batches, call, encode, expected

READERS = LANGS + tuple(lang + "-" + mode for mode in ("both", "decode", "encode")
                        for lang in ("go", "rust"))
RUNS = 24


def chat():
    rng = random.Random(13)
    phrases = ['ok', '👍🏽', 'Hallo, ist das noch da?', '明日の会議は何時？',
               'هل وصل الملف؟', 'проверю после обеда 🚀', 'café & thé <3',
               'please check "draft"\n\tC:\\work\\log', '👩🏾‍💻 ready?']

    def event(i):
        room = f"team-{rng.randrange(37)}"
        kind = {0: "Joined", 1: "Left"}.get(i % 41, "Posted")
        body = ""
        if kind == "Posted":
            body = " ".join(rng.choices(phrases, k=rng.choice([1, 1, 2, 4, 9, 32])))
        fact = dict(kind=kind, room=room, actor=f"user-{rng.randrange(800)}",
                    body=body, id=rng.randbytes(16).hex())
        if body and i % 7 == 0:
            fact.update(metadata=dict(reply=dict(id=rng.randbytes(16).hex()),
                                      mentions=["@ana", "@李"]),
                        attachments=[dict(name='図 "v2".png', size=rng.randrange(1 << 20),
                                          preview=base64.b64encode(rng.randbytes(384)).decode())])
        return dict(subject=f"room.{room}.{kind.lower()}", payload=encode(fact).decode())

    return [[event(i*64+j) for j in range(64)] for i in range(192)]


def app():
    """Eight rooms. Follow decide() with current revisions and unique post IDs."""
    rng = random.Random(42)
    batches = []
    for n in range(8):
        room = f"room-{n}"

        def fact(kind, actor, body="", post_id=""):
            payload = dict(kind=kind, room=room, actor=actor, body=body, id=post_id)
            return dict(subject=f"room.{room}.{kind.lower()}", payload=encode(payload).decode())

        batches.append([fact("Created", "ana"), fact("Joined", "ana")])
        batches.append([fact("Joined", "li")])
        for i in range(21):
            text = rng.choice(["好的 👍", "danke!", 'check "notes"\nC:\\chat', "شكراً",
                               "let’s meet at 10 👩🏽‍💻", "почти готово", "🫶"])
            body = " ".join([text] * rng.choice([1, 1, 1, 2, 5]))
            batches.append([fact("Posted", "li" if i % 2 else "ana", body, rng.randbytes(16).hex())])
        batches.append([fact("Left", "li")])
    return batches


def cases():
    yield "app", app()
    yield "padded", batches(*CASES[2])
    data = chat()
    yield "chat", data
    # Hold the outer JSON byte length of every string constant.
    yield "flat", [[dict(item, payload="x"*(len(encode(item["payload"]))-2))
                    for item in batch] for batch in data]


def prepare(root, data):
    path = root / "r3.json"
    (root / "input").write_bytes(encode(data))
    call(root, "blood", "init")
    call(root, "blood", "append")
    raw = path.read_bytes()
    size = struct.unpack_from("<Q", raw, 12)[0]
    want = expected(json.loads(raw[28:28+size]), data)
    for reader in READERS:
        for suffix in ("", "-profile"):
            assert call(root, reader+suffix, "verify") == want, reader
    with tempfile.TemporaryDirectory(dir=root) as db:
        args = [db, "1111", "1111,2222,3333"]
        subprocess.run([OUT / "server", "init", *args], check=True, stdout=subprocess.PIPE)
        (Path(db) / "r3.json").write_bytes(raw)
        report = subprocess.check_output([OUT / "server", "verify-local", *args])
        items = [item for batch in data[:-1] for item in batch]
        subjects = len({item["subject"] for item in items})
        total = sum(len(item["payload"].encode()) for item in items)
        assert report.startswith(f"records={len(items)} subjects={subjects} bytes={total} ".encode()), report
    return raw


def memory(root, reader, binary=False):
    env = os.environ.copy()
    go = reader.startswith("go")
    if not go:
        env["DYLD_INSERT_LIBRARIES"] = str(OUT / "alloc.dylib")
    mode = ("bin-alloc" if go else "bin-replay") if binary else "alloc"
    p = subprocess.run([OUT / reader, mode, root, str(RUNS)], env=env,
                       check=True, capture_output=True)
    counters = p.stdout.splitlines()[1] if go else re.search(rb"alloc (.*)", p.stderr)[1]
    result = list(map(int, counters.split()))
    assert len(result) == 5 and min(result[:4]) > 0
    return result


def measure(root, reader, profile):
    binary = reader + ("-profile" if profile else "")
    p = subprocess.run(["/usr/bin/time", "-l", OUT / binary, "replay", root, str(RUNS)],
                       capture_output=True, check=True)
    elapsed, samples, *extra = p.stdout.splitlines()
    ns = json.loads(samples)
    rss = int(re.search(rb"(\d+)\s+maximum resident", p.stderr)[1])
    assert len(ns) == RUNS and min(ns) > 0 and sum(ns) <= int(elapsed)
    phases = list(map(int, extra[0].split())) if profile else []
    if profile:
        assert len(phases) == 5 and 0 < sum(phases) <= int(elapsed)
    else:
        phases = [ns[0], median(ns)]
    return [int(elapsed), rss, *phases]


def benchmark(root):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case bytes sha256 round position reader runs first plain_ns rss first_ns p50_ns "
                     "profile_ns profile_rss read_ns frame_ns decode_ns apply_ns encode_ns "
                     "allocs allocated frees freed gc").split())
    files = []
    for name, data in cases():
        directory = root / name
        directory.mkdir()
        raw = prepare(directory, data)
        digest = hashlib.sha256(raw).hexdigest()
        print(name, len(raw), digest, file=sys.stderr)
        files.append((name, directory, raw, digest))
    for rep in range(len(READERS)):
        offset = rep % len(files)
        for name, directory, raw, digest in files[offset:] + files[:offset]:
            for pos, reader in enumerate(READERS[rep:]+READERS[:rep]):
                order = (True, False) if rep % 2 else (False, True)
                runs = {profile: measure(directory, reader, profile) for profile in order}
                counts = memory(directory, reader)
                assert (directory / "r3.json").read_bytes() == raw
                writer.writerow([name, len(raw), digest, rep, pos, reader, RUNS,
                                 "profile" if order[0] else "plain", *runs[False], *runs[True], *counts])
                sys.stdout.flush()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        if sys.argv[1:] == ["--check"]:
            check(Path(directory), READERS)
            # Known out-of-schema difference. Sonic accepts duplicate keys.
            root = Path(directory)
            path = root / "r3.json"
            path.unlink()
            call(root, "blood", "init")
            snap = path.read_bytes()
            path.write_bytes(snap + frame(len(snap), b'{"promised":3,"through":0,"tip":8,"tip":7}'))
            for reader in READERS:
                accepts = reader in ("go-decode", "go-both")
                result = call(root, reader, "verify", fail=not accepts)
                if accepts:
                    assert result == (json.loads(snap[28:]), 7)
            print("Writer probes and nine recovery readers passed, including expected duplicate-key difference")
        else:
            benchmark(Path(directory))

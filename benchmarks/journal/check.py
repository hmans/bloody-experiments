"""Cross-language compatibility and fault tests. Run after build.sh."""
from pathlib import Path
import json
import struct
import tempfile
import subprocess

from run import LANGS, OUT, LIMIT, batches, call, encode, expected


def crc(data):
    value = 0xffffffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return value ^ 0xffffffff


def frame(at, body, magic=b"R3D3", size=None):
    head = struct.pack("<4sQQI", magic, at, len(body) if size is None else size, crc(body))
    return head + struct.pack("<I", crc(head)) + body


def check(root, readers=LANGS):
    path = root / "r3.json"
    data = batches(3, 2, 64)
    data[0][0]["payload"] = "a&b<>ß🐝" + "x"*53
    assert len(data[0][0]["payload"].encode()) == 64
    (root / "input").write_bytes(encode(data))
    call(root, "blood", "init")
    first = path.read_bytes()
    snapshot = json.loads(first[28:])
    assert first == frame(0, encode(snapshot), b"R3V3")
    logs = [first]
    for i, batch in enumerate(data):
        body = encode(dict(promised=3, through=i, tip=i+1, accept=batch, learn=[]))
        logs.append(logs[-1] + frame(len(logs[-1]), body))

    for writer in LANGS:
        for probe in ({}, {"SHORT_WRITE": "1"}, {"R3_FAIL_SYNC": "1"}):
            call(root, "blood", "init")
            fail = "R3_FAIL_SYNC" in probe
            call(root, writer, "append", fail=fail, probe=probe)
            trace = (root / "trace").read_text()
            if "SHORT_WRITE" in probe:
                assert trace == "".join("W"*((len(b)-len(a)+31)//32)+"FC"
                                        for a, b in zip(logs, logs[1:])), trace
            else:
                assert trace == "WFC" * (1 if fail else len(data)), trace
            # A failed sync does not roll back a write. No second append is allowed.
            assert path.read_bytes() == logs[1 if fail else -1]
            if not fail:
                written = path.read_bytes()
                for reader in readers:
                    assert call(root, reader, "verify") == expected(snapshot, data)

        # Also boot the unmodified production recovery path on a separate copy.
        with tempfile.TemporaryDirectory(dir=root) as db:
            args = [db, "1111", "1111,2222,3333"]
            subprocess.run([OUT / "server", "init", *args], check=True)
            (Path(db) / "r3.json").write_bytes(written)
            report = subprocess.check_output([OUT / "server", "verify-local", *args])
            assert report.startswith(b"records=4 subjects=3 bytes=256 "), report

    def verify(raw, want=None):
        path.write_bytes(raw)
        for reader in readers:
            result = call(root, reader, "verify", fail=want is None)
            assert result == want, (reader, len(raw), result)

    for i in range(len(first)):
        verify(first[:i])
    for i in range(len(logs[-2]), len(logs[-1])):
        verify(logs[-1][:i], expected(snapshot, data[:-1]))
    for i in (0, 24, 28, len(first)+3, len(first)+25, len(logs[-1])-1):
        damaged = bytearray(logs[-1])
        damaged[i] ^= 1
        verify(damaged)
    at = len(first)
    for bad in (frame(at, b""), frame(at, b"x", size=LIMIT-at-27),
                frame(at+1, b"x"), frame(at, b"x", b"R3V3"), frame(at, b"{")):
        verify(first + bad)
    verify(bytes(LIMIT+1))
    verify(frame(0, b'{"suffix":[{}]}', b"R3V3"))
    verify(first + frame(at, b'{"promised":3,"through":0,"tip":8,"learn":null}'))
    verify(first + frame(at, b'{"promised":3,"through":0,"tip":8,'
                             b'"accept":[{"subject":"a","payload":"\xff"}]}'))

    for key in ("promised", "through", "tip", "accept", "learn"):
        obj = dict(promised=3, through=0, tip=8, accept=[], learn=[])
        del obj[key]
        verify(first + frame(at, encode(obj)), (snapshot, 8) if key in ("accept", "learn") else None)
    verify(first + frame(at, encode(dict(promised=3, through=0, tip=8, accept=[{}]))))

    def delta(log, promised=3, through=0, accept=None, learn=None):
        return log + frame(len(log), encode(dict(promised=promised, through=through,
                           tip=7, accept=accept or [], learn=learn or [])))

    verify(delta(logs[1], accept=data[1]))
    verify(delta(logs[1], promised=2))
    verify(delta(delta(logs[1], promised=4), promised=4, through=1))
    verify(delta(first, through=1, accept=data[1], learn=data[0]))
    verify(delta(first, through=1, learn=data[0]),
           (dict(snapshot, suffix=[dict(sequence=1, subject="r3.batch",
                                         payload=encode(data[0]).decode())]), 7))
    log = first
    for _ in range(256):
        log = delta(log)
    verify(log, (snapshot, 7))
    verify(delta(log))
    for raw in (b"", bytes(LIMIT)):
        path.write_bytes(raw)
        for lang in LANGS:
            call(root, lang, "append", fail=True)
            assert path.read_bytes() == raw
    path.unlink()
    path.symlink_to(root / "input")
    for lang in LANGS:
        call(root, lang, "append", fail=True)
    for reader in readers:
        call(root, reader, "verify", fail=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        check(Path(directory))
    print("Three writers, three readers, short writes, full sync, EIO and recovery passed")

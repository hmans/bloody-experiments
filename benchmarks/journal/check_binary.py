"""Run after build.sh --recovery. No benchmark process participates in the oracle."""
from pathlib import Path
from struct import pack
import tempfile

from check import WRITERS, check, crc, frame, probe_writer
from compare import JSON
from oracle import INITIAL, delta, journal, record, recovered, snapshot
from run import LIMIT, OUT, call, encode


def first(v):
    return frame(0, snapshot(v), b"R3VB")


def extend(log, **fields):
    return log + frame(len(log), delta(**fields), b"R3DB")


def check_binary(root):
    path = root / "r3.bin"
    a = [dict(subject="🍯", payload='opaque "ß"\n\0🐝'), dict(subject="", payload="")]
    b = [dict(subject="b", payload="z"*145)]
    data = [a, b, a]
    (root / "input").write_bytes(encode(data))
    logs = [journal(data[:n], True) for n in range(4)]
    initial = logs[0]
    want, _ = recovered(data, True)
    for writer in WRITERS:
        def init():
            path.unlink(missing_ok=True)
            call(root, writer, "bin-init")

        probe_writer(root, path, writer, WRITERS, init, logs, want, "bin-")

    def verify(raw, vote=None, tip=None):
        path.write_bytes(raw)
        for reader in WRITERS:
            got = call(root, reader, "bin-verify", fail=vote is None)
            if vote is not None:
                assert got == (snapshot(vote), tip), (reader, len(raw))

    for cut in range(len(initial)):
        verify(initial[:cut])
    prior = dict(INITIAL, accepted=3, slot=2, value=b, suffix=[record(1, a)])
    for cut in range(len(logs[-2]), len(logs[-1])):
        verify(logs[-1][:cut], prior, 2)
    for i in (0, 4, 12, 20, 24, 28, len(initial)+2, len(initial)+24, -1):
        damaged = bytearray(logs[-1])
        damaged[i] ^= 1
        verify(damaged)
    at = len(initial)
    for bad in (frame(at, b"", b"R3DB"), frame(at, b"x", b"R3DB", LIMIT-at-27),
                frame(at+1, delta(), b"R3DB"), frame(at, delta(), b"R3VB"),
                frame(at, delta(), b"R3D3"), frame(at, b"x", b"R3DB", 2**64-1)):
        verify(initial + bad)
    verify(frame(0, snapshot(INITIAL), b"R3V3"))
    verify(initial + bytes(27), INITIAL, 0)
    # Valid checksums distinguish codec rejection from frame corruption.
    raw = snapshot(INITIAL)
    for body in (b"\x02"+raw[1:], raw+b"x", raw[:-1], raw[:5]+b"\xff"*4+raw[9:],
                 raw[:9]+b"\xff"+raw[10:], raw[:-12]+b"\xff"*4+raw[-8:]):
        verify(frame(0, body, b"R3VB"))
    body = delta(accept=a)
    for cut in range(1, len(body)):
        verify(initial + frame(at, body[:cut], b"R3DB"))
    for bad in (body+b"x", body[:20]+b"\xff"*4+body[24:], body[:24]+b"\xff"*4+body[28:],
                body.replace("🐝".encode(), b"\xff"*4), body[:-4]+b"\xff"*4,
                body[:20]+pack("<I", 65537)+bytes(65537*8+4)):
        verify(initial + frame(at, bad, b"R3DB"))
    verify(first(dict(INITIAL, accepted=4)))
    verify(first(dict(INITIAL, base=2**64-1, suffix=[record(1, a)])))
    verify(extend(first(dict(INITIAL, base=2**64-1)), through=2**64-1, accept=a))

    # Nonempty snapshot, retained accept, reaccept, vote conflict and
    # certification followed by learn in the same delta. Tips are independent.
    v = dict(INITIAL, quorum=True, tip=91, epoch="ω", group="g", id=2,
             accepted=3, slot=7, base=5, suffix=[record(6, b)], value=a)
    log = first(v)
    verify(log, v, 91)
    verify(extend(log, through=6, accept=a), v, 7)
    verify(extend(log, through=6, accept=b))
    verify(extend(log, through=5))
    verify(extend(log, through=6, promised=2))
    verify(extend(log, through=6, promised=0))
    verify(extend(log, through=8))
    verify(extend(log, through=7, learn=a, accept=b))
    verify(extend(log, through=6, learn=b))
    promised = extend(log, through=6, promised=4)
    verify(promised, dict(v, promised=4), 7)
    verify(extend(promised, through=7, promised=4))
    verify(extend(promised, through=6, promised=4, accept=b),
           dict(v, promised=4, accepted=4, value=b), 7)
    cleared = dict(v, accepted=0, slot=0, value=[])
    verify(extend(log, through=8, learn=b, tip=2**32-1),
           dict(cleared, suffix=[record(6, b), record(7, a), record(8, b)]), 2**32-1)
    verify(extend(log, through=7, learn=b),
           dict(cleared, suffix=[record(6, b), record(7, b)]), 7)
    log = initial
    for _ in range(256):
        log = extend(log)
    verify(log, INITIAL, 7)
    verify(extend(log))
    verify(extend(log)[:-1], INITIAL, 7)
    big = dict(INITIAL, group="x"*(LIMIT-len(initial)+len(INITIAL["group"])))
    assert len(first(big)) == LIMIT
    verify(first(big), big, 0)
    verify(first(big)+b"x")
    for invalid in (b"", first(big)):
        path.write_bytes(invalid)
        for lang in WRITERS:
            call(root, lang, "bin-append", fail=True)
            assert path.read_bytes() == invalid
    path.unlink()
    target = root / "valid.bin"
    target.write_bytes(initial)
    path.symlink_to(target)
    for lang in WRITERS:
        for mode in ("bin-append", "bin-verify"):
            call(root, lang, mode, fail=True)
    assert target.read_bytes() == initial


def check_extra_json(root):
    path = root / "r3.json"
    initial = journal([], False)
    a = [dict(subject="old", payload='opaque "ß"\n🐝')]
    b = [dict(subject="new", payload="👩🏾‍💻")]

    def certified(i, items):
        return dict(sequence=i, subject="r3.batch", payload=encode(items).decode())

    v = dict(INITIAL, quorum=True, tip=91, epoch="ω", group="g", id=2,
             accepted=3, slot=7, base=5, suffix=[certified(6, b)], value=a)
    log = frame(0, encode(v), b"R3V3")
    learned = dict(promised=3, through=8, tip=27, accept=[], learn=b)
    path.write_bytes(log + frame(len(log), encode(learned)))
    want = dict(v, accepted=0, slot=0, value=[],
                suffix=[certified(6, b), certified(7, a), certified(8, b)])
    for lang in JSON:
        assert call(root, lang, "verify") == (want, 27), lang

    body = br'{"promised":3,"through":0,"tip":8,"accept":[{"subject":"s","payload":"abc\uZZZZdef"}]}'
    path.write_bytes(initial + frame(len(initial), body))
    call(root, "odin", "verify", fail=True)
    bad = dict(INITIAL, base=2**64-1, suffix=[dict(sequence=1, subject="x", payload="")])
    log = frame(0, encode(bad), b"R3V3")
    for raw in (log, log+frame(len(log), b'{"promised":3,"through":0,"tip":7}')):
        path.write_bytes(raw)
        for lang in JSON:
            call(root, lang, "verify", fail=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    assert crc(b"123456789") == 0xe3069283
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        root = Path(directory)
        check_extra_json(root)
        check_binary(root)
        print("Binary matrix and fault tests passed", flush=True)
        check(root, JSON, JSON)
        print("JSON matrix and fault tests passed")

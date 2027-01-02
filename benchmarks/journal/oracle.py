"""Independent wire encoder and closed-form recovery for the measured workload."""
from struct import pack

from check import frame
from run import encode, expected

INITIAL = dict(quorum=False, tip=0, group="1111,2222,3333", epoch="", id=1,
               promised=3, accepted=0, slot=0, value=[], suffix=[], base=0)


def blob(s):
    b = s.encode() if isinstance(s, str) else s
    return pack("<I", len(b)) + b


def batch(items):
    return pack("<I", len(items)) + b"".join(
        blob(w["subject"]) + blob(w["payload"]) for w in items)


def snapshot(v):
    return (pack("<BI", v["quorum"], v["tip"]) + blob(v["group"]) + blob(v["epoch"])
            + pack("<QQQQ", v["id"], v["promised"], v["accepted"], v["slot"])
            + batch(v["value"]) + pack("<I", len(v["suffix"]))
            + b"".join(pack("<Q", r["sequence"]) + blob(r["subject"]) + blob(r["payload"])
                       for r in v["suffix"]) + pack("<Q", v["base"]))


def delta(promised=3, through=0, tip=7, accept=(), learn=()):
    return pack("<QQI", promised, through, tip) + batch(accept) + batch(learn)


def journal(data, binary):
    body = snapshot(INITIAL) if binary else encode(INITIAL)
    log = bytearray(frame(0, body, b"R3VB" if binary else b"R3V3"))
    for i, writes in enumerate(data):
        d = dict(promised=3, through=i, tip=i+1, accept=writes, learn=[])
        log.extend(frame(len(log), delta(**d) if binary else encode(d),
                         b"R3DB" if binary else b"R3D3"))
    return bytes(log)


def record(i, writes):
    return dict(sequence=i, subject="r3.batch", payload=batch(writes))


def recovered(data, binary):
    v, tip = expected(INITIAL, data)
    if binary:
        v = dict(v, suffix=[record(i+1, b) for i, b in enumerate(data[:-1])])

    def sample(s):
        b = s.encode() if isinstance(s, str) else s
        return len(b) + b[len(b)//2] if b else 0

    witness = (v["slot"] + v["accepted"] + tip
               + sum(i*(sample(w["subject"]) + sample(w["payload"])) for i, w in enumerate(v["value"], 1))
               + sum(i*(r["sequence"] + sample(r["payload"])) for i, r in enumerate(v["suffix"], 1)))
    return (snapshot(v) if binary else v, tip), witness

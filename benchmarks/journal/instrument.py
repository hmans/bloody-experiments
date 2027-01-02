"""Generate a clocked sibling of the production reader in the build tree."""
from pathlib import Path
import sys

directory = Path(sys.argv[1])
votes = (directory / "votes.blood").read_text()
reader = votes[votes.index("priv fn advance_vote("):]
driver = directory / "journal.blood"
main = driver.read_text()


def edit(src, old, new):
    if src.count(old) != 1:
        raise ValueError(f"expected exactly one {old!r}")
    return src.replace(old, new)


for name, args in [("advance_vote", "mut v: Vote, delta: VoteDelta"),
                   ("read_votes", "bytes: [u8]")]:
    reader = edit(reader, f"fn {name}({args})", f"fn clocked_{name}({args}, mut p: Phases)")
reader = reader.replace(" fails {", " needs { std.sys.Clock } fails {")
reader = edit(reader, "advance_vote(mut vote,delta)", "clocked_advance_vote(mut vote,delta,mut p)")
for value in ("v.value", "delta.learn", "delta.accept"):
    reader = reader.replace(f"std.json.encode({value})", f"batch_json({value},mut p)")
reader = edit(reader, "let header =", "let mark = std.sys.Clock.now()\n        let header =")
reader = edit(reader, "if snapshot {\n", """p.frame += std.sys.Clock.now()-mark
        mark = std.sys.Clock.now()
        if snapshot {
""")
for kind in ("Vote", "VoteDelta"):
    decode = f"std.json.decode_bytes<{kind}>(body)?"
    reader = edit(reader, decode, decode + """
            p.decode += std.sys.Clock.now()-mark
            mark = std.sys.Clock.now()""")

# Stop before branch-local destruction.
reader = edit(reader, "vote = next", "vote = next\n            p.apply += std.sys.Clock.now()-mark")
reader = edit(reader, "tip = delta.tip", "tip = delta.tip\n            p.apply += std.sys.Clock.now()-mark")
main = edit(main, "let begin:", "let p = Phases {}\n    let begin:")
main = edit(main, "let (state,tip) = read_votes(data.view_of())?", """p.read += std.sys.Clock.now()-start
            let (state,tip) = clocked_read_votes(data.view_of(),mut p)?""")
main = edit(main, r'${std.json.encode(times)}\n', r'${std.json.encode(times)}\n${p.read} ${p.frame} ${p.decode} ${p.apply-p.encode} ${p.encode}\n')
driver.write_text(main + """
priv struct Phases {
    read: u64 = 0, frame: u64 = 0, decode: u64 = 0, apply: u64 = 0, encode: u64 = 0,
}

priv fn batch_json(batch: Vec<Write>, mut p: Phases) -> str needs { std.sys.Clock } {
    let mark = std.sys.Clock.now()
    let result = std.json.encode(batch)
    p.encode += std.sys.Clock.now()-mark
    result
}

""" + reader)

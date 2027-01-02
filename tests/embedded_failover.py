"""Inject stalls and partitions in a disposable copy. No hooks in release builds."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

base = Path(__file__).resolve().parents[1]


def replace(path, needle, replacement):
    text = path.read_text()
    assert text.count(needle) == 1, needle
    path.write_text(text.replace(needle, replacement))


def pause(stage):
    return '''    if std.sys.Fs.exists("${v.db.root}/STAGE")? {
        std.sys.Fs.write_durable("${v.db.root}/paused",std.bytes.of_str("STAGE"),.Stable)?
        std.sys.Clock.sleep(.{ ns: 30000000000 })
    }
'''.replace("STAGE", stage)


with tempfile.TemporaryDirectory(dir=base / ".context") as directory:
    root = Path(directory)
    for name in ("workspace.blood", "package.lock"):
        shutil.copy(base / name, root)
    for name in ("bloodstream", "bloodflow", "bloodstone", "bloodychat", "cli"):
        (root / name).mkdir()
        for src in (base / name).glob("*.blood"):
            shutil.copy(src, root / name)
    peer = root / "bloodstone/peer.blood"
    node = root / "bloodstone/node.blood"
    voter = root / "bloodstone/replication.blood"
    replace(peer, '    learn(mut v,q)?\n    // Followers', pause("majority") + '    learn(mut v,q)?\n    // Followers')
    replace(peer, '    if !round_trip(mut v,"accept")', pause("minority") + '    if !round_trip(mut v,"accept")')
    needle = 'priv fn learn(mut v: Voter, q: Request) needs { std.sys.Fs }'
    replace(voter, needle, needle.replace('std.sys.Fs', 'std.sys.Fs, std.sys.Clock'))
    replace(voter, '    if r.first!=', pause("appended") + '    if r.first!=')
    replace(node, '    if !valid(q) { return packet(v,"invalid") }', '''    if std.sys.Fs.exists("no-resubmission")? {
        std.sys.Fs.write_durable("resent",b"unexpected",.Stable)?
        return packet(v,"retry")
    }
    if !valid(q) { return packet(v,"invalid") }''')
    replace(node, '    if !propose(mut v,q)?', pause("before") + '    if !propose(mut v,q)?')
    replace(node, '    reply.last = v.vote.tip.position', pause("published") + '    reply.last = v.vote.tip.position')
    replace(peer, '''    needs { std.sys.Clock, std.sys.Net } fails { std.sys.IoError } {
    let until = std.sys.Clock.now()+timeout''', '''    needs { std.sys.Clock, std.sys.Net, std.sys.Fs } fails { std.sys.IoError } {
    if std.sys.Fs.exists("isolate-$id")? || std.sys.Fs.exists("isolate-${msg.from_id}")? { fail node_fault() }
    let until = std.sys.Clock.now()+timeout''')
    binary = root / "fault-node"
    subprocess.run([base / ".context/.blood/bin/blood", "build", "bloodychat.app.main", "--release", "-o", binary],
                   cwd=root, env=dict(os.environ, BLOOD_OFFLINE="1"), check=True)
    subprocess.run(["node", "bloodychat/ui/cluster.mjs"], cwd=base,
                   env=dict(os.environ, CHOSEN_BINARY=str(binary)), check=True)

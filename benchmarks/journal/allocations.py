"""Separate untimed allocation diagnostics for the four binary replay paths."""
import csv
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from oracle import journal
from recovery import RUNS, cases, memory
from run import LANGS, OUT


def diagnostics(root):
    # The native malloc probe cannot see suballocations from the Odin arena.
    # Build a separate copy that reports the cursor immediately before reset.
    src = root / "odin"
    shutil.copytree(Path(__file__).with_name("odin"), src)
    main = src / "main.odin"
    source = main.read_text()
    reset = "virtual.arena_free_all(&arena)"
    assert source.count(reset) == 1
    main.write_text(source.replace(reset, "fmt.println(arena.total_used)\n\t\t"+reset))
    exe = root / "observe"
    subprocess.run(["mise", "x", "odin@dev-2026-11a", "--", "odin", "build", src,
                    "-o:speed", "-microarch:native", f"-out:{exe}"], check=True)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow("case lang runs allocations requested_bytes releases released_bytes gc arena_bytes".split())
    for name, data in cases():
        if name == "flat":
            continue
        (root / "r3.bin").write_bytes(journal(data, True))
        for lang in LANGS:
            counts = memory(root, lang, binary=True)
            writer.writerow([name, lang, RUNS, *counts, ""])
        output = subprocess.check_output([exe, "bin-replay", root, str(RUNS)])
        lines = output.splitlines()
        assert len(lines) == RUNS+2
        sizes = list(map(int, lines[:RUNS]))
        assert min(sizes) > 0
        writer.writerow([name, "odin", RUNS, "", "", "", "", "", sum(sizes)])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        diagnostics(Path(directory))

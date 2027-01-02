"""One local build-cost diagnostic, separate from the storage measurements."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

# build.sh supplies a disposable Blood workspace, including the generated writer.
stage = Path(sys.argv[1])
here = Path(__file__).resolve().parent
for lang, source, check, build, env in (
    ("blood", "bloodstream/journal.blood", "blood check",
     "blood build bloodstream.main --release -o app", None),
    ("go", "journal.go", "go vet .", "go build -o app .", "GOCACHE"),
    ("rust", "journal.rs", "cargo check --locked", "cargo build --locked --release", "CARGO_TARGET_DIR"),
):
    for kind, cmd in (("check", check), ("build", build)):
        root = stage / f"{lang}-{kind}"
        root.mkdir()
        if lang == "blood":
            for name in ("bloodstream", "bloodflow"):
                shutil.copytree(stage / name, root / name)
            for name in ("workspace.blood", "package.lock"):
                shutil.copy(stage / name, root)
        else:
            for name in (source, "binary" + Path(source).suffix, "profile_false.go",
                         "go.mod", "go.sum", "Cargo.toml", "Cargo.lock"):
                shutil.copy(here / name, root)
        for state in ("clean", "edit"):
            if state == "edit":
                path = root / source
                text = path.read_text()
                assert '"verify"' in text
                path.write_text(text.replace('"verify"', '"inspect"'))
            options = os.environ.copy()
            if env:
                options[env] = str(root / "cache")
            start = time.monotonic()
            subprocess.run(cmd.split(), cwd=root, env=options, check=True, stdout=sys.stderr)
            print(lang, kind, state, round(time.monotonic()-start, 3), flush=True)

#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
mkdir -p .context/tmp
export TMPDIR="$PWD/.context/tmp"

# Independent downloads and installs share no output directories.
(
  if [ ! -x .context/.blood/bin/blood ]; then
    curl -fsSL https://raw.githubusercontent.com/anomalyco/blood/v0.0.30/tools/install/install.sh -o .context/install-blood.sh
    python3 - <<'PYTHON'
import hashlib
from pathlib import Path
if hashlib.sha256(Path(".context/install-blood.sh").read_bytes()).hexdigest() != "aa370ee4ec5204e7c76273840e27af55ca55a72f8171f29de323aae0ad6a2a6e":
    raise SystemExit("Unexpected Blood installer checksum")
PYTHON
    HOME="$PWD/.context" sh .context/install-blood.sh --version 0.0.30
  fi
  .context/.blood/bin/blood --version | grep -F 'blood 0.0.30 '
) &
blood_pid=$!
(
  python3 -m venv .venv
  .venv/bin/python -m pip install 'moto[server]==5.2.7'
) &
python_pid=$!
(
  cd bloodychat/ui
  npm ci --no-fund --no-audit
  if [ -z "${CHROME_CHANNEL:-}" ]; then
    PLAYWRIGHT_SKIP_BROWSER_GC=1 ./node_modules/.bin/playwright install chromium --only-shell
  fi
) &
ui_pid=$!

status=0
for pid in "$blood_pid" "$python_pid" "$ui_pid"; do
  wait "$pid" || status=1
done
exit "$status"

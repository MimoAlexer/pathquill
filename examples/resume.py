"""Reconcile an offline edit, save a new checkpoint and restart without repeats."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)


def run(*args):
    return subprocess.run([cli, *args], capture_output=True, timeout=10, check=True).stdout


with tempfile.TemporaryDirectory(prefix="pathquill-restart-") as home:
    tree = Path(home) / "work"
    tree.mkdir()
    note = tree / "release.txt"
    note.write_bytes(b"draft\n")
    note.chmod(0o640)
    start, end = Path(home) / "first", Path(home) / "second"
    watch = ["watch", "--root", f"docs={tree}", "--scans", "1", "--debounce-ms", "0"]
    if run(*watch, "--include", "**/*.txt", "--checkpoint", start):
        raise SystemExit("fresh baseline should be silent")

    note.write_bytes(b"final\n")
    (tree / "temporary.log").write_bytes(b"outside saved selection\n")
    stream = run(*watch, "--from", start, "--checkpoint", end)
    expected = json.loads(run("diff", start, end))
    if json.loads(stream) != dict(expected, scan=1) or expected["path"] != "release.txt":
        raise SystemExit("restart did not recover the expected edit")
    if run(*watch, "--from", end):
        raise SystemExit("restart repeated a settled event")
    sys.stdout.buffer.write(stream)

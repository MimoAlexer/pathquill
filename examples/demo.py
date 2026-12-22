"""A repeatable build-tree audit using only the public executable."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)


def call(*args, expected=0):
    result = subprocess.run([cli, *args], capture_output=True, timeout=10)
    if result.returncode != expected:
        raise SystemExit(f"unexpected status {result.returncode}: {result.stderr.decode()}")
    return result.stdout


with tempfile.TemporaryDirectory(prefix="pathquill-demo-") as tmp:
    root = Path(tmp) / "build"
    root.mkdir()
    old = Path(tmp) / "before.ndjson"
    new = Path(tmp) / "after.ndjson"
    for name, data in [("config.txt", "debug\n"), ("obsolete.txt", "old\n"),
                       ("notes.tmp", "ignored\n")]:
        (root / name).write_text(data)
        (root / name).chmod(0o644)
    (root / "current").symlink_to("config.txt")
    source = ("--root", f"build={root}")
    snap = ("snapshot", *source, "--exclude", "**/*.tmp")
    if call(*snap, "--output", old) or old.read_bytes() != call(*snap):
        raise SystemExit("file output differs from standard output")
    (root / "config.txt").write_text("final\n")  # Same size, different content.
    (root / "obsolete.txt").rename(root / "new.txt")
    (root / "notes.tmp").write_text("still ignored\n")
    os.replace(root / "current", root / "previous.tmp")
    (root / "current").mkdir(mode=0o755)
    (root / "current").chmod(0o755)
    call(*snap, "--output", new)
    events = call("diff", "--check", old, new, expected=1)
    if events != call("check", old, *source, expected=1):
        raise SystemExit("live and saved comparisons disagree")
    if call("check", new, *source):
        raise SystemExit("new snapshot does not match the live tree")
    actual = [(row["event"], row["path"]) for row in map(json.loads, events.splitlines())]
    expected = [("modified", "config.txt"), ("replaced", "current"),
                ("added", "new.txt"), ("removed", "obsolete.txt")]
    if actual != expected:
        raise SystemExit(f"unexpected changes: {actual!r}")
    view = sys.argv[2:] or ["events"]
    if view not in (["events"], ["moves"], ["summary"]):
        raise SystemExit("choose events, moves or summary")
    moves = call("diff", "--moves", old, new)
    if moves != call("check", "--moves", old, *source, expected=1):
        raise SystemExit("move reports differ")
    paired = list(map(json.loads, moves.splitlines()))
    if ([row["event"] for row in paired] != ["modified", "replaced", "moved"]
            or paired[-1]["from_path"] != "obsolete.txt" or paired[-1]["path"] != "new.txt"):
        raise SystemExit("move inference failed")
    summary = call("diff", "--moves", "--summary", old, new)
    stats = json.loads(summary)
    if (stats["changes"], stats["moved"], stats["bytes_delta"]) != (3, 1, 0):
        raise SystemExit("summary totals failed")
    sys.stdout.buffer.write({"events": events, "moves": moves, "summary": summary}[view[0]])

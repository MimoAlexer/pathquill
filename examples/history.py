"""Show two changes invisible to a comparison of just the first and last states."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

CLI = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)


def run(*args, code=0):
    result = subprocess.run([CLI, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    if result.returncode != code:
        raise SystemExit(f"unexpected status {result.returncode}: {result.stderr.decode()}")
    return result.stdout


with tempfile.TemporaryDirectory(prefix="pq-history-") as tmp:
    home = Path(tmp)
    stages = [home / name for name in ("before", "during", "after")]
    with tempfile.TemporaryDirectory(prefix="pq-release-") as work:
        root = Path(work)
        source = ("snapshot", "--root", f"app={root}", "--output")
        config = root / "config.txt"
        config.write_bytes(b"stable")
        config.chmod(0o640)
        run(*source, stages[0])
        config.write_bytes(b"canary")
        marker = root / "in-progress"
        marker.write_bytes(b"busy")
        run(*source, stages[1])
        config.write_bytes(b"stable")
        marker.rename(home / "finished")
        run(*source, stages[2])

    if run("diff", "--check", stages[0], stages[2]):
        raise SystemExit("endpoints should be identical")
    stream = run("history", "--check", *stages, code=1)
    rows = list(map(json.loads, stream.splitlines()))
    actual = [(r["path"], r["changes"], r["net"]) for r in rows]
    if actual != [("config.txt", 2, "restored"), ("in-progress", 2, "transient")]:
        raise SystemExit(f"history mismatch: {actual!r}")
    summary = run("history", "--summary", *stages)
    totals = json.loads(summary)
    if totals["changes"] != 4 or totals["net_changes"] != 0:
        raise SystemExit("transition counts disagree")
    sys.stdout.buffer.write(summary if "--summary" in sys.argv[2:] else stream)

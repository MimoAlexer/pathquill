"""Audit an archived watch recording after the source tree and work files are gone."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from watch_record import demo as record_preview


def demo(cli, home):
    # Record a banner preview and rollback. Retain only the recording on disk.
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        work = Path(tmp)
        record_preview(cli, work)
        original = (work / "before.pq").read_bytes()
        (work / "record").rename(home / "archive")

    def run(command, *args, status=0):
        p = subprocess.run([cli, command, "--recording", "archive", "--stream-steps", *args],
                           cwd=home, stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{command} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    digest = json.loads(original.splitlines()[0])["sha256"]
    receipt = json.loads(run("verify"))
    if receipt != dict(schema="pathquill.chain.v1", valid=True, deltas=2, entries=1,
                       base=digest, target=digest):
        raise SystemExit("the recording does not describe a complete two-step rollback")

    # The endpoints match, but both the preview and its hidden backup were real.
    summary = json.loads(run("history", "--summary", "--check", status=1))
    fields = ("snapshots", "changes", "restored", "transient", "net_changes")
    if tuple(summary[k] for k in fields) != (3, 4, 1, 1, 0):
        raise SystemExit("unexpected activity in the recording")
    for command, name in (("history", "audit.ndjson"), ("replay", "final.pq"),
                          ("squash", "compact.delta")):
        if run(command, "--output", name):
            raise SystemExit(f"{command} also wrote to standard output")

    rows = (home / "audit.ndjson").read_bytes().splitlines()
    activity = [(r["path"], r["net"]) for r in map(json.loads, rows)]
    if activity != [("banner.txt", "restored"), ("previous.txt", "transient")]:
        raise SystemExit("the saved report missed a temporary change")
    if (home / "final.pq").read_bytes() != original:
        raise SystemExit("replay differs from the original inventory")
    delta = json.loads((home / "compact.delta").read_bytes())
    if (delta["base"], delta["target"], delta["changes"]) != (digest, digest, 0):
        raise SystemExit("the rollback should leave an empty endpoint delta")
    return dict(steps=receipt["deltas"], changes=summary["changes"], activity=activity,
                endpoint_changes=delta["changes"], replay_matches=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recording-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

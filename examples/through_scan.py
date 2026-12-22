"""Recover the last recorded build before a rollback and audit the current tree."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from history_by_step import demo as make_release


def demo(cli, home):
    # The generated recording has a preview at scan 2, a hold at 7 and rollback at 11.
    complete = make_release(cli, home)
    archive = ("--recording", "archive")
    roots = ("--root", "web=build-3/web", "--root", "ops=build-3/ops")

    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    # Scan 9 had no saved step. Its latest persisted state is the hold at scan 7.
    cutoff = (*archive, "--through-scan", "9")
    run("replay", *cutoff, "--stream-steps", "--output", "investigation.pq")
    held = (home / "hold.pq").read_bytes()
    if (home / "investigation.pq").read_bytes() != held:
        raise SystemExit("the replay did not recover the build on hold")
    receipt = json.loads(run("verify", *cutoff))
    digest = json.loads(held.splitlines()[0])["sha256"]
    if not receipt["valid"] or receipt["deltas"] != 2 or receipt["target"] != digest:
        raise SystemExit("verification did not stop at the selected build")

    history = run("history", *cutoff, "--by-step", "--stream-steps", "--check", status=1)
    expected = b"".join(complete.splitlines(keepends=True)[:4])
    rows = list(map(json.loads, history.splitlines()))
    if history != expected or [r["scan"] for r in rows] != [2, 2, 7, 7]:
        raise SystemExit("expected both labels through the hold, excluding rollback")

    # The latest recording agrees with the live tree. The earlier state reveals the rollback.
    if run("check", *archive, *roots):
        raise SystemExit("the current release should match the last saved step")
    changes = run("check", *cutoff, *roots, status=1)
    edits = [(r["root"], r["path"], r["event"]) for r in map(json.loads, changes.splitlines())]
    if changes != run("diff", "hold.pq", "restored.pq") or edits != [
            ("ops", "deploy.lock", "removed"), ("web", "banner.txt", "removed"),
            ("web", "channel.txt", "modified")]:
        raise SystemExit("the live check did not identify the rollback")

    for scan, snapshot in [(0, "archive/base.pq"), (1, "archive/base.pq"),
                           (2, "preview.pq"), (11, "restored.pq"), (99, "restored.pq")]:
        if run("replay", *archive, "--through-scan", str(scan)) != (home / snapshot).read_bytes():
            raise SystemExit(f"unexpected state through scan {scan}")
    return dict(requested_scan=9, recovered_scan=rows[-1]["scan"], steps=receipt["deltas"],
                latest_matches_live=True, changes_since_hold=edits)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-through-scan-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

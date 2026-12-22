"""Record a preview and its rollback, including a backup hidden from the live report."""

import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time


def observe(cli, home, roots, rollback):
    command = [cli, "watch", *roots, "--from", "before.pq", "--record-steps", "record",
               "--only", "banner.txt", "--summary", "--debounce-ms", "0",
               "--scans", "2", "--interval-ms", "750"]
    with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, bufsize=0,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            # Wait for a complete first summary. No sleep or startup timing guess.
            first = b""
            deadline = time.monotonic() + 10
            while b"\n" not in first:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([child.stdout], [], [], left)[0]:
                    raise SystemExit("timed out waiting for the preview")
                part = child.stdout.read(4096)
                if not part:
                    _, err = child.communicate(timeout=3)
                    raise SystemExit(f"watch ended before the preview {err!r}")
                first += part
            rollback()
            rest, err = child.communicate(timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
    if child.returncode:
        raise SystemExit(f"watch failed with status {child.returncode} {err!r}")
    return [json.loads(line) for line in (first + rest).splitlines()]


def demo(cli, home):
    def run(*args):
        return subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, timeout=10, check=True).stdout

    site, record = home / "site", home / "record"
    site.mkdir()
    record.mkdir()
    roots = ("--root", "site=site")
    banner, backup = site / "banner.txt", site / "previous.txt"
    banner.write_bytes(b"Welcome\n")
    run("snapshot", *roots, "--output", "before.pq")
    banner.rename(backup)
    banner.write_bytes(b"Preview offer\n")
    run("snapshot", *roots, "--output", "preview.pq")

    # A single rename restores the banner and removes the hidden backup.
    rows = observe(cli, home, roots, lambda: backup.replace(banner))
    if [(r["scan"], r["changes"], r["modified"]) for r in rows] != [(1, 1, 1), (2, 1, 1)]:
        raise SystemExit("expected two banner edits")
    base = record / "base.pq"
    first, last = [record / f"step-{scan:020d}.delta" for scan in (1, 2)]
    if set(record.iterdir()) != {base, first, last}:
        raise SystemExit("expected the starting inventory and two settled steps")
    before = (home / "before.pq").read_bytes()
    if base.read_bytes() != before or run("snapshot", *roots) != before:
        raise SystemExit("the recording or live rollback missed the starting state")
    if (first.read_bytes() != run("delta", "before.pq", "preview.pq") or
            last.read_bytes() != run("delta", "preview.pq", "before.pq")):
        raise SystemExit("the saved steps missed a change outside the live report")
    if run("replay", base, first, last) != before:
        raise SystemExit("the recorded chain did not reproduce the original inventory")
    history = run("history", base, "--step", first, "--step", last)
    activity = [(r["path"], r["net"], r["changes"]) for r in map(json.loads, history.splitlines())]
    if activity != [("banner.txt", "restored", 2), ("previous.txt", "transient", 2)]:
        raise SystemExit("the audit missed the preview or its rollback")
    return dict(reported_edits=len(rows), saved_steps=2, history=activity, replay_matches=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-record-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

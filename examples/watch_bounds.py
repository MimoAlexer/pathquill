"""Drain a deployment backlog in one complete poll, then bound a quiet watch."""

import argparse
import json
from pathlib import Path
import statistics
import time
import subprocess
import tempfile


def demo(cli, home, timing):
    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p

    site = home / "site"
    site.mkdir()
    roots = ("--root", "site=site")
    pages = ["about.html", "help.html", "index.html"]
    for page in pages:
        (site / page).write_bytes(b"v1\n")
    (site / "build.id").write_bytes(b"41\n")
    run("snapshot", *roots, "--output", "before.pq")

    # During downtime three pages changed, a new page arrived and the build ID advanced.
    for page in pages:
        (site / page).write_bytes(b"v2\n")
    (site / "legal.html").write_bytes(b"new\n")
    (site / "build.id").write_bytes(b"42\n")

    def watch(baseline, *options, polls=1, status=1):
        p = run("watch", *roots, "--from", baseline, "--debounce-ms", "0",
                "--stats", "--check", *options, status=status)
        if [json.loads(line)["scan"] for line in p.stderr.splitlines()] != list(range(1, polls + 1)):
            raise SystemExit(f"expected {polls} completed poll(s)")
        return [json.loads(line) for line in p.stdout.splitlines()]

    report = ("--only", "**/*.html", "--event", "modified", "--interval-ms", "10", "--scans", "2")
    details = watch("before.pq", *report, "--max-events", "2")
    if [(r["scan"], r["path"], r["event"]) for r in details] != [(1, p, "modified") for p in pages]:
        raise SystemExit("the threshold must let all three edits through")

    # A single summary row represents three events. The added page also affects totals.
    row, = watch("before.pq", *report, "--max-events", "2", "--summary", "--checkpoint", "current.pq")
    if row != dict(schema="pathquill.summary.v1", scan=1, root="site", changes=3, added=0, removed=0,
                   modified=3, replaced=0, moved=0, files_before=3, files_after=4,
                   bytes_before=9, bytes_after=13, bytes_delta=4):
        raise SystemExit("unexpected deployment summary")
    if (home / "current.pq").read_bytes() != run("snapshot", *roots).stdout:
        raise SystemExit("the checkpoint missed a change outside the report")

    # With a threshold of four, the two hidden changes leave room for a second poll.
    if watch("before.pq", *report, "--max-events", "4", polls=2) != details:
        raise SystemExit("unexpected edits on a quiet second poll")

    # Resume the complete checkpoint. A 50 ms duration caps the one-minute interval.
    durations = []
    for _ in range(7 if timing else 1):
        start = time.monotonic_ns()
        if watch("current.pq", "--duration-ms", "50", "--interval-ms", "60000",
                 "--max-events", "2", status=0):
            raise SystemExit("the saved state should already cover the entire deployment")
        durations.append((time.monotonic_ns() - start) / 1_000_000)
    result = dict(max_events=2, completed_batch=[r["path"] for r in details],
                  checkpoint_matches=True, quiet_polls=1, duration_ms=50)
    if timing:
        result.update(quiet_runs=len(durations), median_wall_ms=round(statistics.median(durations), 2),
                      range_ms=[round(min(durations), 2), round(max(durations), 2)])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=Path("./pathquill"))
    parser.add_argument("--timing", action="store_true", help="time seven fresh quiet watches")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-bounds-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve(), args.timing), separators=(",", ":")))

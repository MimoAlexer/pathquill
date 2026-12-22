"""Recover a brief preview release and operations hold from a zero-change rollback."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    record = home / "archive"
    record.mkdir()
    base = record / "base.pq"
    snapshots = (base, "preview.pq", "hold.pq", "restored.pq")
    old, new, banner, lock = b"stable\n", b"preview\n", b"Preview open\n", b"paused\n"
    for i, saved in enumerate(snapshots):
        release = home / f"build-{i}"
        web, ops = release / "web", release / "ops"
        web.mkdir(parents=True)
        ops.mkdir()
        (ops / "policy.txt").write_bytes(b"Keep rollback available\n")
        (web / "channel.txt").write_bytes(new if i in (1, 2) else old)
        if i in (1, 2):
            (web / "banner.txt").write_bytes(banner)
        if i == 2:
            (ops / "deploy.lock").write_bytes(lock)
        run("snapshot", "--root", f"web={web}", "--root", f"ops={ops}", "--output", saved)
    if run("diff", base, snapshots[-1], "--check"):
        raise SystemExit("the rollback should leave no endpoint edits")

    # Model a recording with changes at three nonconsecutive polls.
    scans = (2, 7, 11)
    steps = []
    for scan, before, after in zip(scans, snapshots, snapshots[1:]):
        path = record / f"step-{scan:020d}.delta"
        run("delta", before, after, "--output", path)
        steps.extend(("--step", path))

    def row(step, root, added=0, removed=0, modified=0, size=0):
        return dict(schema="pathquill.history-step.v1", step=step, scan=None, root=root,
                    changes=added + removed + modified, added=added, removed=removed,
                    modified=modified, replaced=0, files_delta=added - removed, bytes_delta=size)

    def lines(rows):
        return b"".join(json.dumps(r, separators=(",", ":")).encode() + b"\n" for r in rows)

    growth = len(new) - len(old) + len(banner)
    expected = [row(1, "ops"), row(1, "web", added=1, modified=1, size=growth),
                row(2, "ops", added=1, size=len(lock)), row(2, "web"),
                row(3, "ops", removed=1, size=-len(lock)),
                row(3, "web", removed=1, modified=1, size=-growth)]
    history = ("history", "--by-step", "--check")
    for inputs in (snapshots, (base, *steps, "--stream-steps")):
        if run(*history, *inputs, status=1) != lines(expected):
            raise SystemExit("unexpected snapshot or explicit-step history")

    # Only the recording assigns original scan numbers to these transitions.
    archive = (*history, "--recording", record, "--stream-steps")
    actual = run(*archive, status=1)
    if actual != lines(dict(r, scan=scans[r["step"] - 1]) for r in expected):
        raise SystemExit("the recording lost a quiet label or original scan number")
    quiet = run(*archive, "--label", "ops", "--only", "policy.txt")
    if quiet != lines(dict(row(i, "ops"), scan=n) for i, n in enumerate(scans, 1)):
        raise SystemExit("unchanged policy should produce three quiet rows and status zero")
    return actual


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-by-step-") as tmp:
        sys.stdout.buffer.write(demo(binary, Path(tmp).resolve()))

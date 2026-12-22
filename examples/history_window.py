"""Isolate a short preview rollback between setup and a later deployment."""

import json
from pathlib import Path
import stat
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

    archive = home / "record"
    archive.mkdir()
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        saved = []
        for scan, channel in [(0, "draft"), (3, "stable"), (8, "preview"), (13, "stable"), (21, "patched")]:
            tree = Path(tmp) / str(scan)
            tree.mkdir()
            (tree / "channel.txt").write_bytes((channel + "\n").encode())
            if scan >= 3:
                (tree / "setup.txt").write_bytes(b"Ready\n")
            if scan == 8:
                (tree / "preview.lock").write_bytes(b"paused\n")
            if scan == 21:
                (tree / "patch.txt").write_bytes(b"Follow-up release\n")
            path = tree.parent / f"{scan}.pq" if scan else archive / "base.pq"
            run("snapshot", "--root", f"web={tree}", "--output", path)
            if saved:
                run("delta", saved[-1], path, "--output", archive / f"step-{scan:020d}.delta")
            saved.append(path)

        # The window begins with the state at scan 3 and ends at scan 13.
        if run("diff", saved[1], saved[3], "--check"):
            raise SystemExit("the preview did not roll back completely")
        reference = run("history", *saved[1:4], "--check", status=1)

    # Approve the complete prefix through 14, including the earlier setup step.
    prefix = ("--recording", archive, "--through-scan", "14")
    run("seal", *prefix, "--output", "approved.seal")
    seal = json.loads((home / "approved.seal").read_bytes())
    if (seal["deltas"], seal["last_scan"]) != (3, 13):
        raise SystemExit("expected setup, preview and rollback in the approved prefix")
    history = ("history", *prefix, "--expect-seal", "approved.seal", "--check")
    window = (*history, "--after-scan", "5", "--stream-steps")
    report = home / "activity.ndjson"
    if run(*window, "--output", report, status=1):
        raise SystemExit("saved history also wrote to standard output")
    if report.lstat().st_mode != (stat.S_IFREG | 0o600) or report.read_bytes() != reference:
        raise SystemExit("the private report differs from the three selected observations")

    summary = json.loads(run(*window, "--summary", status=1))
    if summary != dict(schema="pathquill.history-summary.v1", root="web", snapshots=3, paths=2,
                       changes=4, added=1, removed=1, modified=2, replaced=0,
                       net_changes=0, restored=1, transient=1):
        raise SystemExit("setup or follow-up activity leaked into the window")
    rows = list(map(json.loads, run(*window, "--by-step", status=1).splitlines()))
    steps = [(r["step"], r["scan"], r["files_delta"], r["bytes_delta"]) for r in rows]
    if steps != [(1, 8, 1, 8), (2, 13, -1, -8)]:
        raise SystemExit("unexpected local step numbers, scan numbers or sizes")
    quiet = json.loads(run(*history, "--after-scan", "14", "--summary"))
    if (quiet["snapshots"], quiet["changes"]) != (1, 0):
        raise SystemExit("equal bounds should retain one observation with no changes")
    return dict(approved_steps=seal["deltas"], window_scans=[r["scan"] for r in rows],
                observations=summary["snapshots"], changes=summary["changes"], net_changes=0)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-window-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

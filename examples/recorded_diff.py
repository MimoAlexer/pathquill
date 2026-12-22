"""Compare a docs release with its predecessor and investigate the preview in between."""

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

    record = home / "record"
    record.mkdir()
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        saved = {}
        for scan, text in [(0, "Draft"), (3, "Install"), (8, "Install"), (13, "Install"), (21, "Patch")]:
            tree = Path(tmp) / str(scan)
            tree.mkdir()
            guide = "install.txt" if scan < 8 else "setup.txt"
            (tree / guide).write_bytes((text + "\n").encode())
            (tree / "banner.txt").write_bytes(b"Preview\n" if scan == 8 else b"Stable\n")
            if scan == 8:
                (tree / "review.tmp").write_bytes(b"Awaiting approval\n")
            path = Path(tmp) / f"{scan}.pq" if scan else record / "base.pq"
            run("snapshot", "--root", f"docs={tree}", "--output", path)
            if saved:
                previous = saved[max(saved)]
                run("delta", previous, path, "--output", record / f"step-{scan:020d}.delta")
            saved[scan] = path
        expected = run("diff", saved[3], saved[13], "--moves", "--check", status=1)

    # Only the recording remains. The two cutoffs pick scans 3 and 13.
    prefix = ("--recording", record, "--through-scan", "14")
    run("seal", *prefix, "--output", "release.seal")
    window = (*prefix, "--after-scan", "5", "--expect-seal", "release.seal", "--check")
    diff = ("diff", *window, "--moves")
    report = run(*diff, status=1)
    move = json.loads(report)
    if report != expected or (move["root"], move["event"], move["from_path"], move["path"]) != (
            "docs", "moved", "install.txt", "setup.txt"):
        raise SystemExit("expected just the guide move between the two published versions")
    audit = home / "release.ndjson"
    if run(*diff, "--stream-steps", "--chunk-entries", "1", "--output", audit, status=1):
        raise SystemExit("the saved report should leave standard output empty")
    if audit.lstat().st_mode != (stat.S_IFREG | 0o600) or audit.read_bytes() != expected:
        raise SystemExit("the private streamed report differs from the endpoint comparison")

    # History counts the move as a removal and an addition, plus four preview edits.
    history = json.loads(run("history", *window, "--summary", status=1))
    if history != dict(schema="pathquill.history-summary.v1", root="docs", snapshots=3, paths=4,
                       changes=6, added=2, removed=2, modified=2, replaced=0,
                       net_changes=2, restored=1, transient=1):
        raise SystemExit("the preview activity was lost or the later patch leaked in")
    hidden = run("history", *window, "--net", "restored", "--net", "transient", status=1)
    activity = {row["path"]: row["net"] for row in map(json.loads, hidden.splitlines())}
    if activity != {"banner.txt": "restored", "review.tmp": "transient"}:
        raise SystemExit("unexpected preview activity")
    return dict(scans=[3, 13], moved=[move["from_path"], move["path"]],
                changes_in_history=history["changes"], preview_activity=activity)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-diff-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

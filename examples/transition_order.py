"""Reconstruct a failed rollout in scan order across API and web release trees."""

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
        previous = None
        for scan in (0, 3, 5, 8, 11, 15, 22):
            tree = Path(tmp) / str(scan)
            api, web = tree / "api", tree / "web"
            api.mkdir(parents=True)
            web.mkdir()
            (web / "build.id").write_bytes(str(scan).encode())
            (web / "banner.txt").write_bytes(b"Maintenance" if 5 <= scan < 15 else b"Ready")
            (api / "config.txt").write_bytes(b"v2" if scan in (8, 22) else b"v1")
            if scan == 8:
                (api / "rollback.lock").write_bytes(b"Paused")
                (web / "error.txt").write_bytes(b"Unavailable")
            path = Path(tmp) / f"{scan}.pq" if scan else record / "base.pq"
            run("snapshot", "--root", f"web={web}", "--root", f"api={api}", "--output", path)
            if previous:
                run("delta", previous, path, "--output", record / f"step-{scan:020d}.delta")
            previous = path

    # Isolate changes that disappeared by the end of the incident. The build ID kept advancing.
    history = ("history", "--recording", record, "--after-scan", "4", "--through-scan", "18",
               "--transitions", "--net", "restored", "--net", "transient", "--check")
    timeline = run(*history, "--order", "step", status=1)
    rows = list(map(json.loads, timeline.splitlines()))
    expected = [(1, 5, "web", "banner.txt", "modified"),
                (2, 8, "api", "config.txt", "modified"),
                (2, 8, "api", "rollback.lock", "added"),
                (2, 8, "web", "error.txt", "added"),
                (3, 11, "api", "config.txt", "modified"),
                (3, 11, "api", "rollback.lock", "removed"),
                (3, 11, "web", "error.txt", "removed"),
                (4, 15, "web", "banner.txt", "modified")]
    actual = [(r["step"], r["scan"], r["root"], r["path"], r["event"]) for r in rows]
    if actual != expected:
        raise SystemExit("unexpected incident sequence")
    for before, rollback in ((0, 7), (1, 4), (2, 5), (3, 6)):
        a, b = rows[before], rows[rollback]
        if (a["before"], a["after"]) != (b["after"], b["before"]):
            raise SystemExit("incomplete rollback")

    # The same edits are grouped by path by default.
    by_path = run(*history, status=1)
    if by_path != run(*history, "--order", "path", status=1):
        raise SystemExit("explicit path order differs from the default")
    grouped = sorted(rows, key=lambda r: (r["root"], r["path"], r["step"]))
    if list(map(json.loads, by_path.splitlines())) != grouped:
        raise SystemExit("changing order lost or altered edits")

    audit = home / "incident.ndjson"
    if run(*history, "--order", "step", "--stream-steps", "--chunk-entries", "1",
           "--output", audit, status=1):
        raise SystemExit("the saved report should leave standard output empty")
    if audit.lstat().st_mode != (stat.S_IFREG | 0o600) or audit.read_bytes() != timeline:
        raise SystemExit("the private streamed timeline differs from the ordinary report")
    return dict(maintenance_scan=rows[0]["scan"], error_scan=rows[3]["scan"],
                rollback_scan=rows[4]["scan"], ready_scan=rows[-1]["scan"], edits=len(rows))


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-transition-order-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

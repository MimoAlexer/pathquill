"""Explain a temporary bundle size spike using only the saved release recording."""

import hashlib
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
    payload = bytes(range(256)) * 128
    size = len(payload)
    copies = ("bundle/examples/runtime.bin", "bundle/runtime.bin", "shared/runtime.bin")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        previous = None
        for scan in (0, 4, 11, 16):
            tree = Path(tmp) / str(scan)
            if scan >= 4:
                (tree / "bundle").mkdir(parents=True)
                (tree / "bundle/manifest").write_bytes(b"ok\n")
            # A packaging error copied the shared runtime into two bundle folders.
            for name in copies if scan == 11 else ("shared/runtime.bin",):
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            current = Path(tmp) / f"{scan}.pq" if scan else record / "base.pq"
            run("snapshot", "--root", f"app={tree}", "--output", current)
            if previous:
                run("delta", previous, current, "--output", record / f"step-{scan:020d}.delta")
            previous = current

    # The build trees are gone. Pin the prefix through the faulty release.
    source = ("--recording", record)
    prefix = (*source, "--through-scan", "12")
    run("seal", *prefix, "--output", "release.seal")
    approved = (*prefix, "--expect-seal", "release.seal", "--check")

    def audit(command, expected, *options):
        args = (command, *approved, *options)
        wanted = b"".join(json.dumps(row, separators=(",", ":")).encode() + b"\n" for row in expected)
        if run(*args, status=1) != wanted:
            raise SystemExit(f"unexpected {command} report")
        report = home / f"{command}.ndjson"
        if run(*args, "--stream-steps", "--chunk-entries", "1", "--output", report, status=1):
            raise SystemExit("a saved report should leave standard output empty")
        if report.lstat().st_mode != (stat.S_IFREG | 0o600) or report.read_bytes() != wanted:
            raise SystemExit(f"unexpected private {command} report")

    # The gap at scan 6 selects the last good build at scan 4.
    jump = dict(schema="pathquill.growth.v1", root="app", path="bundle", depth=1,
                files_before=1, files_after=3, bytes_before=3, bytes_after=3 + 2*size, bytes_delta=2*size)
    audit("growth", [jump], "--after-scan", "6", "--direction", "increase")
    digest = hashlib.sha256(payload).hexdigest()
    members = [dict(schema="pathquill.duplicate.v1", root="app", path=name, size=size,
                    sha256=digest, copies=3) for name in copies]
    audit("duplicates", members, "--min-bytes", str(size))
    totals = json.loads(run("duplicates", *approved, "--min-bytes", str(size), "--summary", status=1))
    if totals != dict(schema="pathquill.duplicates.v1", files=3, bytes=3*size, groups=1,
                      duplicate_paths=3, extra_paths=2, extra_bytes=jump["bytes_delta"]):
        raise SystemExit("the duplicate payloads should explain the entire increase")

    # The latest build at scan 16 is clean, so a final-state audit alone misses the incident.
    if run("growth", *source, "--after-scan", "6", "--check") or run("duplicates", *source, "--check"):
        raise SystemExit("unexpected remaining growth or duplicate files")
    return dict(folder=jump["path"], increase_bytes=jump["bytes_delta"], copies=copies,
                extra_bytes=totals["extra_bytes"], latest_clean=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-storage-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

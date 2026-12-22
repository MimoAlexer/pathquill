"""Explain which release edits were canceled, forced to settle or hidden from a report."""

import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args):
        return subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                              capture_output=True, check=True, timeout=10)

    def metrics(scan, started=0, updated=0, canceled=0, pending=0, settled=0, forced=0, selected=0):
        row = dict(schema="pathquill.debounce.v1", scan=scan, started=started, updated=updated,
                   canceled=canceled, pending=pending, settled=settled, forced=forced, selected=selected)
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    web, meta = home / "web", home / "meta"
    web.mkdir()
    meta.mkdir()
    roots = ("--root", "web=web", "--root", "meta=meta")
    banner, guide, index, notes = [web / name for name in ("banner.txt", "guide.txt", "index.txt", "notes.txt")]
    for page in (banner, guide, index, notes):
        page.write_bytes(b"v1")
        page.chmod(0o644)
    build = meta / "build.id"
    build.write_bytes(b"41")
    run("snapshot", *roots, "--output", "before.pq")
    baseline = run("watch", *roots, "--debounce-stats", "--scans", "1")
    if baseline.stdout or baseline.stderr != metrics(1):
        raise SystemExit("expected zero activity on a fresh baseline")

    # Five paths differ when the release monitor resumes.
    for page in (banner, guide, index):
        page.write_bytes(b"v2")
    notes.chmod(0o600)
    build.write_bytes(b"42")
    args = [cli, "watch", *roots, "--from", "before.pq", "--label", "web", "--ignore-mode",
            "--summary", "--check", "--stats", "--debounce-stats", "--checkpoint", "after.pq",
            "--scans", "2", "--interval-ms", "750", "--debounce-ms", "60000", "--max-delay-ms", "1"]
    with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, bufsize=0,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            # Wait for both scan and debounce metrics before changing the generated files.
            first = b""
            while first.count(b"\n") < 2:
                if not select.select([child.stderr], [], [], 5)[0]:
                    raise SystemExit("timed out waiting for the first poll")
                part = child.stderr.read(4096)
                if not part:
                    raise SystemExit(f"watch ended before the first poll {first!r}")
                first += part
            banner.write_bytes(b"v1")
            index.write_bytes(b"v3")
            output, rest = child.communicate(timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
    if child.returncode != 1:
        raise SystemExit(f"unexpected watch status {child.returncode} {first + rest!r}")

    scan1, queued, scan2, final = (first + rest).splitlines(keepends=True)
    for i, line in enumerate((scan1, scan2), 1):
        row = json.loads(line)
        if (row["schema"], row["scan"]) != ("pathquill.scan.v1", i):
            raise SystemExit("scan metrics must precede the matching debounce metrics")
    if queued != metrics(1, started=5, pending=5):
        raise SystemExit("expected five pending paths")
    if final != metrics(2, updated=1, canceled=1, settled=4, forced=4, selected=2):
        raise SystemExit("expected one cancellation and four forced settlements")

    # The web summary reports two edits. The checkpoint also saves the mode and build ID.
    summary = json.loads(output)
    if (summary["root"], summary["scan"], summary["changes"], summary["modified"]) != ("web", 2, 2, 2):
        raise SystemExit("expected one web summary for the guide and index")
    if (home / "after.pq").read_bytes() != run("snapshot", *roots).stdout:
        raise SystemExit("the checkpoint missed a settled edit")
    result = json.loads(final)
    return dict(initially_pending=json.loads(queued)["pending"], canceled=result["canceled"],
                updated=result["updated"], forced=result["forced"], visible=result["selected"],
                hidden=result["settled"] - result["selected"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-debounce-stats-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

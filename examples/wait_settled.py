"""Wait for a hidden build ID update before checkpointing a public page release."""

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

    site = home / "site"
    site.mkdir()
    page, build = site / "index.html", site / "build.id"
    page.write_bytes(b"Draft")
    build.write_bytes(b"41")
    roots = ("--root", "site=site")
    run("snapshot", *roots, "--output", "before.pq")
    page.write_bytes(b"Published")

    # The public page triggers the stop condition. The build ID is outside the report.
    args = [cli, "watch", *roots, "--from", "before.pq", "--only", "index.html",
            "--until-change", "--wait-settled", "--checkpoint", "release.pq", "--check",
            "--debounce-stats", "--debounce-ms", "60000", "--max-delay-ms", "1",
            "--interval-ms", "600", "--scans", "5"]
    with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, bufsize=0,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            # Start the second edit only after the first observation has been accepted.
            first = b""
            while b"\n" not in first:
                if not select.select([child.stderr], [], [], 5)[0]:
                    raise SystemExit("timed out waiting for the first observation")
                part = child.stderr.read(4096)
                if not part:
                    raise SystemExit(f"watch ended before the first observation {first!r}")
                first += part
            build.write_bytes(b"42")
            output, rest = child.communicate(timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
    if child.returncode != 1:
        raise SystemExit(f"unexpected watch status {child.returncode} {first + rest!r}")
    event = json.loads(output)
    if (event["scan"], event["root"], event["path"], event["event"]) != (2, "site", "index.html", "modified"):
        raise SystemExit("expected only the page update on scan two")

    metrics = list(map(json.loads, (first + rest).splitlines()))
    counts = [(r["scan"], r["started"], r["pending"], r["settled"], r["forced"], r["selected"])
              for r in metrics]
    if counts != [(1, 1, 1, 0, 0, 0), (2, 1, 1, 1, 1, 1), (3, 0, 0, 1, 1, 0)]:
        raise SystemExit("expected the hidden build ID to settle one poll after the page")
    if (home / "release.pq").read_bytes() != run("snapshot", *roots).stdout:
        raise SystemExit("the checkpoint missed part of the release")

    # A quiet resume can finish immediately with --wait-settled alone.
    quiet = run("watch", *roots, "--from", "release.pq", "--wait-settled", "--check",
                "--debounce-stats", "--interval-ms", "10", "--scans", "3")
    row = json.loads(quiet.stderr)
    if quiet.stdout or (row["scan"], row["pending"], row["settled"]) != (1, 0, 0):
        raise SystemExit("expected one quiet observation")
    return dict(page_reported_at=event["scan"], pending_at_trigger=metrics[1]["pending"],
                checkpoint_at=metrics[-1]["scan"], quiet_resume_polls=row["scan"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-wait-settled-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

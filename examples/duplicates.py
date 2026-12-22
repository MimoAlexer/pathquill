"""Find repeated release payloads across labels without reading the live directories."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-duplicate-demo-") as tmp:
        home = Path(tmp)

        def run(*args, status=0):
            result = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15)
            if result.returncode != status or result.stderr:
                raise SystemExit(f"{args}: exit {result.returncode} {result.stderr!r}")
            return [json.loads(row) for row in result.stdout.split(b"\n") if row]

        with tempfile.TemporaryDirectory(dir=home) as folder:
            linux, source = Path(folder) / "linux", Path(folder) / "source"
            linux.mkdir()
            source.mkdir()
            payload = b"catalog\n" * 1024
            (source / "catalog.txt").write_bytes(payload)
            (linux / "bundled.txt").write_bytes(payload)
            os.link(linux / "bundled.txt", linux / "alias.txt")
            (linux / "manual.txt").write_bytes(b"only in linux\n")
            (linux / "link.txt").symlink_to("bundled.txt")
            for tree in (linux, source):
                (tree / "empty").write_bytes(b"")
            run("snapshot", "--root", f"src={source}", "--root", f"linux={linux}",
                "--output", "before")

        members = run("duplicates", "before", "--check", status=1)
        if [(r["root"], r["path"], r["copies"]) for r in members] != [
                ("linux", "alias.txt", 3), ("linux", "bundled.txt", 3),
                ("src", "catalog.txt", 3)]:
            raise SystemExit(f"unexpected groups: {members!r}")
        summary, = run("duplicates", "before", "--summary")
        if summary != dict(schema="pathquill.duplicates.v1", files=4, bytes=24590,
                           groups=1, duplicate_paths=3, extra_paths=2, extra_bytes=16384):
            raise SystemExit(f"unexpected totals: {summary!r}")
        if run("duplicates", "before", "--label", "src", "--check"):
            raise SystemExit("a unique selected path became a duplicate")
        extra, = run("duplicates", "before", "--summary", "--min-bytes", "0")
        if extra["groups"] != 2 or extra["extra_bytes"] != summary["extra_bytes"]:
            raise SystemExit("including empty files changed logical bytes")
        for row in [*members, summary]:
            print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    main()

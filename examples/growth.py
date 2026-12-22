"""Locate a build-size increase using only two saved snapshots."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-growth-demo-") as tmp:
        home = Path(tmp)

        def run(*args, status=0):
            result = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15)
            if result.returncode != status or result.stderr:
                raise SystemExit(f"{args}: exit {result.returncode} {result.stderr!r}")
            return [json.loads(row) for row in result.stdout.splitlines()]

        with tempfile.TemporaryDirectory(dir=home) as folder:
            root = Path(folder)
            (root / "bin").mkdir()
            (root / "data" / "fonts").mkdir(parents=True)
            (root / "data" / "icons").mkdir()
            (root / "README").write_bytes(b"private build\n")
            (root / "bin" / "tool").write_bytes(b"x" * 8192)
            (root / "data" / "fonts" / "book").write_bytes(b"b" * 1024)
            (root / "data" / "icons" / "home").write_bytes(b"h" * 1024)
            (root / "current").symlink_to("bin/tool")
            run("snapshot", "--root", f"build={root}", "--output", "before")
            (root / "bin" / "tool").write_bytes(b"x" * 4096)
            (root / "data" / "fonts" / "bold").write_bytes(b"b" * 5120)
            (root / "data" / "icons" / "home").rename(root / "data" / "icons" / "menu")
            run("snapshot", "--root", f"build={root}", "--output", "after")

        def report(*opts, status=0):
            return run("growth", "before", "after", *opts, status=status)

        changes = report("--largest", "2", "--check", status=1)
        wanted = [
            dict(schema="pathquill.growth.v1", root="build", path="data", depth=1,
                 files_before=2, files_after=3, bytes_before=2048, bytes_after=7168, bytes_delta=5120),
            dict(schema="pathquill.growth.v1", root="build", path="bin", depth=1,
                 files_before=1, files_after=1, bytes_before=8192, bytes_after=4096, bytes_delta=-4096),
        ]
        if changes != wanted:
            raise SystemExit(f"unexpected directory changes {changes!r}")
        detail, = report("--depth", "2", "--direction", "increase", "--min-bytes", "5120")
        if detail != dict(wanted[0], depth=2, path="data/fonts", files_before=1, files_after=2,
                          bytes_before=1024, bytes_after=6144):
            raise SystemExit(f"unexpected source of growth {detail!r}")
        total, = report("--depth", "0")
        summary, = run("diff", "before", "after", "--summary")
        if (total["bytes_delta"] != 1024 or total["path"] != "." or
                any(total[k] != summary[k] for k in total if k.startswith(("files_", "bytes_")))):
            raise SystemExit(f"totals disagree {total!r} {summary!r}")
        if report("--depth", "0", "--min-bytes", "1025", "--check"):
            raise SystemExit("a root change below the threshold was reported")
        for row in [*changes, detail, total]:
            print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    main()

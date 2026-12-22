"""Spot directory growth in a release whose total logical size stayed flat."""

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

    # Sizes in KiB. Zero means the file is absent in that build.
    plan = [("assets/fonts.pack", 0, 8), ("bin/renderer", 14, 6),
            ("cache/index", 1, 2), ("docs/manual.txt", 3, 1),
            ("locales/es.txt", 0, 2), ("symbols/retired.sym", 1, 0)]
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        for index, snapshot in enumerate(("before.pq", "after.pq"), 1):
            tree = Path(tmp) / f"build-{index}"
            for item in plan:
                if item[index]:
                    path = tree / item[0]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"x" * (1024 * item[index]))
            run("snapshot", "--root", f"app={tree}", "--output", snapshot)

    expected = {}
    for name, old, new in plan:
        folder = name.split("/")[0]
        expected[folder] = dict(schema="pathquill.growth.v1", root="app", path=folder, depth=1,
                                files_before=int(old > 0), files_after=int(new > 0),
                                bytes_before=old * 1024, bytes_after=new * 1024,
                                bytes_delta=(new - old) * 1024)

    def review(name, folders, *options):
        args = ("growth", "before.pq", "after.pq", "--check", *options)
        status = int(bool(folders))
        ordinary = run(*args, status=status)
        rows = list(map(json.loads, ordinary.splitlines()))
        if rows != [expected[key] for key in folders]:
            raise SystemExit(f"unexpected {name} totals or order")
        for batch in (1, 2, 4):
            path = home / f"{name}-{batch}.ndjson"
            if run(*args, "--chunk-entries", str(batch), "--output", path, status=status):
                raise SystemExit("saved growth report also wrote to standard output")
            if path.lstat().st_mode != (stat.S_IFREG | 0o600) or path.read_bytes() != ordinary:
                raise SystemExit(f"unexpected permissions or contents in {path.name}")
        return [(row["path"], row["bytes_delta"]) for row in rows]

    # A root-level comparison is quiet because both builds total 19 KiB.
    review("total", [], "--depth", "0")
    review("directories", sorted(expected))
    # At the cutoff, docs precedes locales because both changed by exactly 2 KiB.
    ranked = review("largest", ["assets", "bin", "docs"], "--largest", "3")
    # Review increases of at least 2 KiB, including the new language pack.
    alerts = review("alerts", ["assets", "locales"], "--direction", "increase", "--min-bytes", "2048")
    return dict(net_bytes=sum(r["bytes_delta"] for r in expected.values()),
                largest_changes=ranked, increases_to_review=alerts)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-external-growth-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

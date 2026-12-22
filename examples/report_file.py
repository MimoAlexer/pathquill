"""Write a private report and metadata delta from two generated inventories."""

import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-report-") as tmp:
        home = Path(tmp)

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode != status or (status != 2 and p.stderr):
                raise SystemExit(f"{args} returned {p.returncode} with {p.stderr!r}")
            return p.stdout

        with tempfile.TemporaryDirectory(dir=home) as folder:
            root = Path(folder)
            for i in range(512):
                (root / f"record-{i:03}.txt").write_bytes(f"unit {i}\n".encode())
            binding = ("--root", f"data={root}")
            run("snapshot", *binding, "--output", "before")
            for item in root.iterdir():
                item.write_bytes(b"new " + item.read_bytes())
            run("snapshot", *binding, "--output", "after")

        args = ("diff", "before", "after", "--check", "--only", "record-0??.txt")
        if run(*args, "--output", "changes.ndjson", status=1):
            raise SystemExit("the saved report also appeared on stdout")
        report = home / "changes.ndjson"
        stored = report.read_bytes()
        if stored != run(*args, status=1):
            raise SystemExit("saved and displayed report bytes diverge")
        rows = list(map(json.loads, stored.splitlines()))
        if len(rows) != 100 or any(row["event"] != "modified" for row in rows):
            raise SystemExit("unexpected selected changes")
        if stat.S_IMODE(report.stat().st_mode) != 0o600:
            raise SystemExit("the saved report was not private")
        run("delta", "before", "after", "--output", "all.delta")
        header = json.loads((home / "all.delta").read_bytes().splitlines()[0])
        if header["changes"] != 512 or run("replay", "before", "all.delta") != (home / "after").read_bytes():
            raise SystemExit("delta did not reconstruct the whole inventory")

        # A damaged final record must not leave even the first valid rows.
        (home / "short").write_bytes((home / "after").read_bytes()[:-1])
        run("diff", "before", "short", "--output", "incomplete", status=2)
        if (home / "incomplete").exists() or list(home.glob(".pathquill-*.tmp")):
            raise SystemExit("invalid input left a partial report")
        print(json.dumps(dict(changes_saved=len(rows), report_bytes=len(stored),
                              delta_operations=header["changes"], replay_matches=True,
                              damaged_input_published=False), separators=(",", ":")))


if __name__ == "__main__":
    main()

"""Preview capture filters, then compare the predicted names with a real snapshot."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-explain-") as tmp:
        home = Path(tmp)

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, capture_output=True, timeout=10,
                               stdin=subprocess.DEVNULL)
            if p.returncode != status or p.stderr:
                raise SystemExit(f"{args} returned {p.returncode}, {p.stderr!r}")
            return p.stdout

        rules = ["--include", "src/**/*.txt", "--exclude", "**/drafts"]
        paths = ["src", "src/doc.txt", "src/drafts", "src/drafts/idea.txt",
                 "src/note.md", "tests", "tests/data.txt"]
        # Query these paths before the tree exists. Ask again with the saved
        # policy after the temporary data has been removed.
        before = run("explain", *rules, "--check", *paths, status=1)
        rows = list(map(json.loads, before.splitlines()))
        if [row["decision"] for row in rows] != [
                "unmatched", "selected", "excluded", "excluded", "unmatched",
                "unmatched", "pruned"]:
            raise SystemExit("unexpected rule explanation")
        if not rows[0]["descend"] or rows[5]["descend"]:
            raise SystemExit("unexpected traversal prediction")

        with tempfile.TemporaryDirectory(dir=home) as root:
            tree = Path(root)
            for name in ("src/doc.txt", "src/drafts/idea.txt", "src/note.md", "tests/data.txt"):
                item = tree / name
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes(b"sample")
            run("snapshot", "--root", f"app={tree}", *rules, "--output", "saved")

        actual = [json.loads(r)["path"] for r in run("inspect", "saved").splitlines()]
        predicted = [row["path"] for row in rows if row["decision"] == "selected"]
        if actual != predicted or run("explain", "--filters-from", "saved", *paths) != before:
            raise SystemExit("predicted and recorded selections differ")
        sys.stdout.buffer.write(before)


if __name__ == "__main__":
    main()

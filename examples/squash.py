"""Compact metadata history while preserving the exact final observation."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-squash-") as folder:
        home = Path(folder)

        def run(*arguments):
            return subprocess.run([cli, *arguments], cwd=home, capture_output=True,
                                  check=True, stdin=subprocess.DEVNULL, timeout=15).stdout

        def header(name):
            with (home / name).open("rb") as stream:
                return json.loads(stream.readline())

        with tempfile.TemporaryDirectory(dir=home) as working:
            tree = Path(working)

            def item(name, value):
                path = tree / name
                path.write_bytes(value)
                path.chmod(0o640)

            def record(name):
                run("snapshot", "--root", f"work={tree}", "--output", name)

            item("config", b"ready")
            item("document", b"first draft")
            record("first")
            item("config", b"editing")
            item("in-progress", b"scratch")
            item("document", b"second draft")
            record("middle")
            item("config", b"ready")
            (tree / "in-progress").unlink()
            item("document", b"final text")
            record("final")

        run("delta", "first", "middle", "--output", "one")
        run("delta", "middle", "final", "--output", "two")
        run("squash", "first", "one", "two", "--output", "compact")
        direct = run("delta", "first", "final")
        if direct != (home / "compact").read_bytes() or header("compact")["changes"] != 1:
            raise SystemExit("compacted delta disagrees with the observed endpoints")
        receipt = json.loads(run("verify", "first", "compact"))
        result = run("replay", "first", "compact")
        if result != (home / "final").read_bytes() or receipt["target"] != header("final")["sha256"]:
            raise SystemExit("compacted replay did not reproduce the final inventory")
        print(json.dumps(dict(
            input_operations=header("one")["changes"] + header("two")["changes"],
            net_operations=header("compact")["changes"],
            chain_bytes=(home / "one").stat().st_size + (home / "two").stat().st_size,
            compact_bytes=len(direct), reproduced=True), separators=(",", ":")))


if __name__ == "__main__":
    main()

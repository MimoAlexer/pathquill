"""Compare a chunked capture with an ordinary snapshot of two generated trees."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def populate(home):
    # Creation order differs from byte order. Punctuation sorts before the
    # slash in pack/00.dat, while the zero in pack0 sorts after it.
    for tree in ("right", "left"):
        for name in ("pack0", "pack", "pack!", "pack.old"):
            folder = home / tree / name
            folder.mkdir(parents=True)
            for i in reversed(range(12)):
                (folder / f"{i:02}.dat").write_bytes(f"{i:02}\n".encode())
    for raw in (b"left/pack/\xff.dat", b"left/pack/\x80.dat", b"right/pack!/\xfe.dat"):
        (home / os.fsdecode(raw)).write_bytes(b"raw")
    (home / "right/pack/latest.dat").symlink_to("../pack0/00.dat")
    (home / "left/pack/ignored.dat").write_bytes(b"excluded")


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-chunks-") as tmp:
        home = Path(tmp)
        populate(home)
        roots = ("--root", "zulu=right", "--root", "alpha=left")
        # Capture matching leaves even though their parent rows are absent.
        capture = ("snapshot", *roots, "--include", "**/*.dat", "--exclude", "**/ignored.dat")

        def run(*args):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode:
                raise SystemExit(f"{args[0]} exited with {p.returncode} {p.stderr!r}")
            return p

        ordinary = run(*capture).stdout
        result = run(*capture, "--chunk-entries", "17", "--output", "saved", "--jobs", "3", "--stats")
        saved = (home / "saved").read_bytes()
        if result.stdout or saved != ordinary:
            raise SystemExit("chunked capture differed from the ordinary snapshot")
        stats = json.loads(result.stderr)
        if (stats["roots"], stats["entries"], stats["files"], stats["bytes_hashed"]) != (2, 100, 99, 297):
            raise SystemExit("unexpected scan totals")

        receipt = json.loads(run("verify", "saved").stdout)
        if receipt["valid"] is not True or receipt["entries"] != 100:
            raise SystemExit("saved inventory failed verification")
        rows = [json.loads(line) for line in saved.splitlines()[1:]]
        keys = [(r["root"], r["path"].encode() if r["path"] is not None
                 else bytes.fromhex(r["path_hex"])) for r in rows]
        links = [(r["path"], r["target"]) for r in rows if r["kind"] == "symlink"]
        raw_names = sum("path_hex" in r for r in rows)
        if (keys != sorted(set(keys)) or raw_names != 3 or ("alpha", b"pack/ignored.dat") in keys
                or links != [("pack/latest.dat", "../pack0/00.dat")]):
            raise SystemExit("unexpected path order, filter result or link target")
        if run("check", "saved", *roots).stdout:
            raise SystemExit("the live trees differ from the saved inventory")
        print(json.dumps(dict(roots=2, entries=len(rows), chunk_entries=17, raw_names=raw_names,
                              links=len(links), snapshot_bytes=len(saved), byte_identical=True,
                              verified=True, live_changes=0), separators=(",", ":")))


if __name__ == "__main__":
    main()

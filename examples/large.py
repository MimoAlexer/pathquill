"""Exercise pure manifest operations under a child-only address space limit."""

import argparse
import hashlib
import json
from pathlib import Path
import resource
import stat
import subprocess
import tempfile
import time


def line(record):
    return json.dumps(record, separators=(",", ":")).encode() + b"\n"


def generate(path, entries, changed=False):
    # Stream synthetic rows instead of creating hundreds of thousands of files.
    # The canonical data describes a flat directory of one-byte records.
    header = dict(schema="pathquill.snapshot.v1", roots=["data"], include=[], exclude=[],
                  entries=entries)
    digest = hashlib.sha256(line(header))
    content = [hashlib.sha256(c).hexdigest().encode() for c in (b"A", b"B")]
    with path.open("xb") as target:
        target.write(line(dict(header, sha256="0" * 64)))
        for i in range(entries):
            d = content[int(changed and i == entries - 1)]
            row = (b'{"root":"data","path":"entry-%09d","kind":"file","mode":"0644",'
                   b'"size":1,"sha256":"%s"}\n' % (i, d))
            target.write(row)
            digest.update(row)
        target.seek(0)
        target.write(line(dict(header, sha256=digest.hexdigest())))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binary", type=Path)
    args.add_argument("--rows", type=int, default=200000)
    args.add_argument("--limit-mib", type=int, default=48)
    config = args.parse_args()
    if not 1 <= config.rows <= 1000000 or not 0 <= config.limit_mib <= 32768:
        args.error("use 1–1000000 rows and 0–32768 MiB, with 0 to skip the memory limit")
    cli = config.binary.resolve(strict=True)

    def set_limit():
        n = config.limit_mib * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (n, n))

    def run(*command):
        t0 = time.perf_counter()
        result = subprocess.run([cli, *command], capture_output=True, stdin=subprocess.DEVNULL,
                                preexec_fn=set_limit if config.limit_mib else None, timeout=120)
        elapsed = (time.perf_counter() - t0) * 1000
        name = " ".join(str(c) for c in command if not isinstance(c, Path))
        print(f"{name:16} {elapsed:9.2f} ms   exit {result.returncode}")
        if result.returncode:
            raise SystemExit(result.stderr.decode("utf-8", errors="replace"))
        return [json.loads(record) for record in result.stdout.splitlines()]

    with tempfile.TemporaryDirectory(prefix="pq-large-") as tmp:
        a, b = Path(tmp) / "a", Path(tmp) / "b"
        generate(a, config.rows)
        generate(b, config.rows, True)
        print(f"{config.rows:,} rows each, {a.stat().st_size + b.stat().st_size:,} bytes total")
        if config.limit_mib:
            print(f"Child virtual address space capped at {config.limit_mib} MiB.")
        receipt, = run("verify", a)
        change, = run("diff", a, b)
        summary, = run("diff", "--summary", a, b)
        delta_header, operation = run("delta", a, b)
        inventory, = run("inspect", "--summary", a)
        largest = run("inspect", "--largest", "10", b)
        if (inventory["bytes"] != config.rows or inventory["files"] != config.rows
                or [item["path"] for item in largest] !=
                [f"entry-{i:09}" for i in range(min(config.rows, 10))]):
            raise SystemExit("the inventory summary or bounded ranking was inconsistent")
        if not (receipt["entries"] == config.rows and receipt["valid"]
                and change["event"] == "modified"
                and change["path"] == f"entry-{config.rows - 1:09}"
                and summary["files_before"] == summary["files_after"] == config.rows
                and summary["changes"] == summary["modified"] == delta_header["changes"] == 1
                and operation["op"] == "put" and operation["path"] == change["path"]):
            raise SystemExit("the large fixture comparison returned inconsistent results")
        # Every size ties. A very large rank must reproduce the entire
        # input in path order, including the distinct last digest.
        ranked = Path(tmp) / "ranked"
        if run("inspect", b, "--largest", str(config.rows), "--chunk-entries", "2048",
               "--output", ranked) or ranked.lstat().st_mode != (stat.S_IFREG | 0o600):
            raise SystemExit("unexpected ranked result destination")
        with b.open("rb") as source, ranked.open("rb") as rows:
            next(source)
            for i, original in enumerate(source):
                if rows.readline() != b'{"schema":"pathquill.entry.v1",' + original[1:]:
                    raise SystemExit(f"incorrect size tie at {i}")
            if rows.read(1):
                raise SystemExit("extra rows after the last tied file")
        print(f"PASS: seven queries including {ranked.stat().st_size:,} bytes of tied file rankings")


if __name__ == "__main__":
    main()

"""Rank signed directory growth in two large synthetic snapshots with sparse parents."""

import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time


ROOTS = ("alpha", "zulu")


def line(record):
    return json.dumps(record, separators=(",", ":")).encode("ascii") + b"\n"


def bucket(index, rows):
    half = rows // 2
    if index <= half:
        return ROOTS[0], f"d{index:06d}"
    return ROOTS[1], f"d{index - half:06d}"


def leaders(rows):
    # Hand-ranked by magnitude, then root and directory name. Four tied
    # directories compete for the final two places. Each tuple lists file sizes.
    mid = rows // 2
    return [
        (1, (), (8192,)),
        (mid - 2, (16, 8208), (32,)),
        (mid + 1, (64,), (8256,)),
        (rows, (8192,), ()),
        (2, (4100,), (4,)),
        (mid + 2, (17,), (12, 4101)),
        (mid - 1, (4096,), (6144,)),
        (rows - 1, (2100,), (52,)),
        (3, (42,), (1066,)),
        (mid, (1066,), (42,)),
        (mid + 3, (1066,), (42,)),
        (rows - 2, (42,), (1066,)),
    ]


@lru_cache(maxsize=64)
def metadata(size):
    return dict(kind="file", mode="0644", size=size, sha256=hashlib.sha256(b"x" * size).hexdigest())


def generate(path, rows, after):
    special = {index: new if after else old for index, old, new in leaders(rows)}
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=["**/*.dat"],
                  exclude=[], entries=rows)
    checksum = hashlib.sha256(line(header))
    count = 0
    with path.open("xb") as out:
        out.write(line(dict(header, sha256="0" * 64)))
        for index in range(1, rows + 1):
            root, name = bucket(index, rows)
            # All other directories change by one to five bytes in either direction.
            size = 32 + index % 7
            if after:
                size += (1 if index % 2 else -1) * (1 + index % 5)
            sizes = special.get(index, (size,))
            for leaf, length in zip(("x.dat", "y.dat"), sizes):
                row = line(dict(root=root, path=f"{name}/{leaf}", **metadata(length)))
                checksum.update(row)
                out.write(row)
                count += 1
        if count != rows:
            raise ValueError("fixture file count mismatch")
        out.seek(0)
        out.write(line(dict(header, sha256=checksum.hexdigest())))


def expected(rows):
    result = []
    for index, before, after in leaders(rows)[:10]:
        root, name = bucket(index, rows)
        result.append(line(dict(schema="pathquill.growth.v1", root=root, path=name, depth=1,
                                files_before=len(before), files_after=len(after),
                                bytes_before=sum(before), bytes_after=sum(after),
                                bytes_delta=sum(after) - sum(before))))
    return b"".join(result)


def run(binary, home, limit_mib, wanted):
    def child_limits():
        signal.alarm(240)
        if limit_mib:
            n = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (n, n))

    command = [binary, "growth", "before", "after", "--largest", "10"]
    # Use files to avoid pipe backpressure. Read only enough to detect extra output.
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=child_limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        print(f"growth --largest 10   {elapsed:.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode:
            err.seek(0)
            message = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(message or f"growth failed with status {child.returncode}")
        out.seek(0)
        if out.read(len(wanted) + 1) != wanted:
            raise SystemExit("unexpected top-ten records or tie order")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=200000, help="files per snapshot (default 200000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables the cap)")
    args = parser.parse_args()
    if not 16 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 16–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-growth-") as tmp:
        home = Path(tmp).resolve()
        before, after = home / "before", home / "after"
        generate(before, args.rows, False)
        generate(after, args.rows, True)
        total = before.stat().st_size + after.stat().st_size
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "disabled"
        print(f"{args.rows:,} changed directories, {total:,} input bytes, "
              f"child address space cap {cap}", flush=True)
        run(binary, home, args.limit_mib, expected(args.rows))
        print("PASS  ten ranked directories match both file counts, byte totals and signed changes")


if __name__ == "__main__":
    main()

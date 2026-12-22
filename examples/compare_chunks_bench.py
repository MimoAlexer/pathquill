"""Measure a dense, batched comparison of two generated Linux directory trees."""

import argparse
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chunk_bench import PATTERN, count, groups, line, payload, populate
from chunk_live_bench import report


def fixtures(home, rows):
    left = home / "left"
    populate(left, rows)
    populate(home / "right", rows)
    # Each group has one inode per side. One in-place edit on the left
    # changes every alias in that group, including a partial last group.
    for group in groups(rows):
        path = left / f"group-{group:06d}" / "item-0000.dat"
        path.write_bytes(b"before-" + payload(group))
        path.chmod(0o644)


def summary(rows):
    after = sum(count(rows, group) * len(payload(group)) for group in groups(rows))
    before = after + rows * len(b"before-")
    return line(dict(schema="pathquill.summary.v1", root="data", changes=rows,
                     added=0, removed=0, modified=rows, replaced=0, moved=0,
                     files_before=rows, files_after=rows, bytes_before=before,
                     bytes_after=after, bytes_delta=after - before))


def verify(path, rows, compact):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("report must be a private regular file with mode 0600")
    if set(path.parent.iterdir()) != {path}:
        raise SystemExit("unexpected files left beside the report")

    # The live-check fixture models the same two inventories directly
    # from the group recipe. Compare canonical bytes one record at a time.
    expected = (summary(rows),) if compact else report(rows, stepped=False)
    seen = 0
    with path.open("rb") as stream:
        for seen, row in enumerate(expected, 1):
            if stream.read(len(row)) != row:
                raise SystemExit(f"report differs at row {seen:,}")
        if stream.read(1) or seen != (1 if compact else rows):
            raise SystemExit("extra bytes or wrong report row count")
    return info.st_size


def measure(binary, home, path, args, compact):
    command = [binary, "compare", "--left", "data=left", "--right", "data=right",
               "--include", PATTERN, "--chunk-entries", str(args.chunk_entries),
               "--output", path, "--check"]
    if compact:
        command.append("--summary")

    def limits():
        signal.alarm(600)
        if args.limit_mib:
            cap = args.limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        out.seek(0)
        err.seek(0)
        reason = err.read(4096)
        if child.returncode != 1 or out.read(1) or reason:
            raise SystemExit(f"expected exit 1 and silent streams, got {child.returncode} "
                             f"with stderr {reason!r}")
    size = verify(path, args.rows, compact)
    label = "summary" if compact else "detail"
    print(f"{label:8} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
          f"exit 1   {size:,} saved bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=80000, help="paths per side (default 80000)")
    parser.add_argument("--chunk-entries", type=int, default=2048, help="batch size (default 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    parser.add_argument("--also-summary", action="store_true",
                        help="repeat both captures and save a one-line summary")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 paths and 1–1000000 chunk entries")
    if not 0 <= args.limit_mib <= 32768:
        parser.error("use 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-compare-chunks-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} paths in {len(groups(args.rows)):,} hard-link groups per side, "
              f"batches of {args.chunk_entries:,}, child address space cap {cap}", flush=True)
        for compact in ((False, True) if args.also_summary else (False,)):
            with tempfile.TemporaryDirectory(prefix="saved-", dir=home) as folder:
                measure(binary, home, Path(folder) / "report.ndjson", args, compact)
        if {path.name for path in home.iterdir()} != {"left", "right"}:
            raise SystemExit("unexpected files left in the working directory")
        print(f"PASS  {args.rows:,} modified paths, private mode 0600 output, no console bytes")


if __name__ == "__main__":
    main()

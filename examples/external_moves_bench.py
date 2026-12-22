"""Benchmark bounded move detection on two dense synthetic Linux inventories."""

import argparse
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import fields, line, seal


def roots(rows):
    split = (rows + 1) // 2
    return (("alpha", 0, split), ("idle", split, 0), ("zulu", split, rows - split))


def source(root, count, destination):
    # Alpha destinations precede all sources and reverse their order.
    # Zulu destinations follow all sources and rotate the content IDs.
    if root == "alpha":
        return count - 1 - destination
    return (destination + count // 3) % count


def name(root, count, index, new, key="path"):
    # Some records need escaped JSON. Each side also exercises a raw-byte
    # field at the end of one label, after every printable path.
    high = new == (root == "zulu")
    if high and index == count - 1:
        return {key: None, key + "_hex": "ff"}
    prefix = "z" if high else "a"
    suffix = '\n"\\' if index % 4093 == 0 else ""
    return {key: f"{prefix}-artifact-{index:09d}{suffix}"}


def metadata(identity, new):
    # Distinct contents but many identical sizes per label. A mode change
    # on one third of the moves must not break a unique content match.
    data = f"move/{identity:09d}".encode("ascii") + b"x" * (identity % 31)
    info = fields(data)
    if new and identity % 3 == 0:
        info["mode"] = "0755"
    return info


def inventory(rows, new):
    for root, offset, count in roots(rows):
        for index in range(count):
            identity = offset + (source(root, count, index) if new else index)
            yield line(dict(root=root, **name(root, count, index, new), **metadata(identity, new)))


def fixtures(home, rows):
    header = dict(schema="pathquill.snapshot.v1", roots=[r for r, _, _ in roots(rows)],
                  include=[], exclude=[], entries=rows)
    for new, path in ((False, "before"), (True, "after")):
        seal(home / path, header, inventory(rows, new))


def expected(rows, compact):
    for root, offset, count in roots(rows):
        if compact:
            size = sum(14 + i % 31 for i in range(offset, offset + count))
            yield line(dict(schema="pathquill.summary.v1", root=root, changes=count,
                            added=0, removed=0, modified=0, replaced=0, moved=count,
                            files_before=count, files_after=count, bytes_before=size,
                            bytes_after=size, bytes_delta=0))
            continue
        # Move records are ordered by destination, independently of the
        # signature order used to match them or the source inventory order.
        for dest in range(count):
            old = source(root, count, dest)
            yield line(dict(schema="pathquill.change.v1", root=root,
                            **name(root, count, dest, True), event="moved",
                            **name(root, count, old, False, "from_path"),
                            basis="unique-file-content", before=metadata(offset + old, False),
                            after=metadata(offset + old, True)))


def verify(path, rows, compact):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("expected a private regular report with mode 0600")
    if set(path.parent.iterdir()) != {path}:
        raise SystemExit("unexpected files left beside the report")
    seen = 0
    with path.open("rb") as report:
        for seen, row in enumerate(expected(rows, compact), 1):
            if report.read(len(row)) != row:
                raise SystemExit(f"move report differs at row {seen:,}")
        if report.read(1) or seen != (3 if compact else rows):
            raise SystemExit("unexpected report row count or trailing bytes")
    return info.st_size


def measure(binary, home, path, args, compact):
    command = [binary, "diff", "before", "after", "--moves", "--chunk-entries",
               str(args.chunk_entries), "--output", path, "--check"]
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
    parser.add_argument("--rows", type=int, default=80000, help="unique file moves (default 80000)")
    parser.add_argument("--chunk-entries", type=int, default=2048, help="batch size (default 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    parser.add_argument("--also-summary", action="store_true",
                        help="repeat the comparison and verify per-root totals")
    args = parser.parse_args()
    if not 2 <= args.rows <= 100000 or not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 2–100000 moves and 1–1000000 chunk entries")
    if not 0 <= args.limit_mib <= 32768:
        parser.error("use 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-external-moves-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} unique moves, batches of {args.chunk_entries:,}, "
              f"child address space cap {cap}", flush=True)
        for compact in ((False, True) if args.also_summary else (False,)):
            with tempfile.TemporaryDirectory(prefix="saved-", dir=home) as folder:
                measure(binary, home, Path(folder) / "report.ndjson", args, compact)
        if {path.name for path in home.iterdir()} != {"before", "after"}:
            raise SystemExit("unexpected files left in the working directory")
        print("PASS  exact destination order and metadata, private output, no console bytes")


if __name__ == "__main__":
    main()

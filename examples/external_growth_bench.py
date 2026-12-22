"""Measure batched growth reports and large tied rankings on synthetic Linux snapshots."""

import argparse
from itertools import islice
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import line, seal
from growth_bench import metadata


PERIOD = 31


def layout(rows):
    return (("alpha", (rows + 1) // 2), ("idle", 0), ("zulu", rows // 2))


def location(label, path):
    if path.startswith(b"\xff"):
        return dict(root=label, path=None, path_hex=path.hex())
    return dict(root=label, path=path.decode("ascii"))


def parent(index, count):
    pair = index // 2
    if pair == (count - 1) // 2:
        return b"\xff-tail"
    return f"pack-{pair:08d}".encode("ascii")


def sizes(label, index):
    # Opposite directions at the same path in the two active roots.
    # Zero denotes an absent leaf. Other leaves grow or shrink in place.
    low = 0 if index % 7 == 0 else 32
    high = low + 1 + index % PERIOD
    if (index % 2 == 0) == (label == "alpha"):
        return low, high
    return high, low


def inventory(roots, side):
    for label, count in roots:
        for i in range(0, count, 2):
            prefix = parent(i, count)
            # Within a parent, the child subtree can sit between two
            # direct files. The child closes first but must sort second.
            if i % 14 == 0:
                yield line(dict(**location(label, prefix + b"/a.dat"), **metadata(3)))
            if i + 1 < count:
                child = sizes(label, i + 1)[side]
                if child:
                    yield line(dict(**location(label, prefix + b"/mid/x.dat"), **metadata(child)))
            direct = sizes(label, i)[side]
            if direct:
                yield line(dict(**location(label, prefix + b"/z.dat"), **metadata(direct)))


def fixtures(home, roots):
    for side, name in enumerate(("before", "after")):
        entries = sum(len(range(0, count, 14)) for _, count in roots)
        entries += sum(bool(sizes(label, i)[side]) for label, n in roots for i in range(n))
        header = dict(schema="pathquill.snapshot.v1", roots=[label for label, _ in roots],
                      include=["**/*.dat"], exclude=[], entries=entries)
        seal(home / name, header, inventory(roots, side))


def rank_limit(roots):
    # Include all magnitudes above 12 bytes, then only half the 12-byte ties.
    higher = sum(len(range(r, n, PERIOD)) for _, n in roots for r in range(12, PERIOD))
    tied = sum(len(range(11, n, PERIOD)) for _, n in roots)
    return higher + tied // 2


def expected(roots, ranked):
    # The periodic recipe gives a direct enumeration in either required
    # order, without collecting or sorting the generated report in Python.
    residues = range(PERIOD - 1, -1, -1) if ranked else (0,)
    stride = PERIOD if ranked else 1
    for residue in residues:
        for label, count in roots:
            for index in range(residue, count, stride):
                path = parent(index, count) + (b"/mid" if index % 2 else b"")
                old, new = sizes(label, index)
                anchor = int(index % 14 == 0)
                yield line(dict(schema="pathquill.growth.v1", **location(label, path), depth=2,
                                files_before=anchor + bool(old), files_after=anchor + bool(new),
                                bytes_before=3 * anchor + old, bytes_after=3 * anchor + new,
                                bytes_delta=new - old))


def verify(path, roots, largest):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("expected a private regular report with mode 0600")
    if set(path.parent.iterdir()) != {path}:
        raise SystemExit("unexpected files beside the report")
    count = largest or sum(n for _, n in roots)
    seen = 0
    with path.open("rb") as report:
        for seen, row in enumerate(islice(expected(roots, bool(largest)), count), 1):
            if report.read(len(row)) != row:
                raise SystemExit(f"growth report differs at row {seen:,}")
        if seen != count or report.read(1):
            raise SystemExit("wrong growth row count or trailing bytes")
    return info.st_size


def measure(binary, home, roots, batch, limit_mib, largest=None):
    def limits():
        signal.alarm(600)
        if limit_mib:
            size = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        output = Path(tmp) / "report.ndjson"
        command = [binary, "growth", "before", "after", "--depth", "2", "--chunk-entries",
                   str(batch), "--output", output, "--check"]
        if largest:
            command.extend(("--largest", str(largest)))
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
        size = verify(output, roots, largest)
        label = f"largest {largest:,}" if largest else "unranked"
        print(f"{label:17} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit 1   {size:,} saved bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=180000, help="changed buckets (default 180000)")
    parser.add_argument("--chunk-entries", type=int,
                        help="batch size (default 2048 or fewer for small fixtures)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 64 <= args.rows <= 300000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 64–300000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    batch = args.chunk_entries or min(2048, args.rows // 32)
    roots = layout(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-external-growth-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, roots)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} changed directories, batches of {batch:,}, "
              f"child address space cap {cap}", flush=True)
        measure(binary, home, roots, batch, args.limit_mib)
        measure(binary, home, roots, batch, args.limit_mib, rank_limit(roots))
        if {path.name for path in home.iterdir()} != {"before", "after"}:
            raise SystemExit("unexpected files left after growth")
        print("PASS  exact directory order and signed changes, including a split tie at 12 bytes")


if __name__ == "__main__":
    main()

"""Measure dense duplicate reports with one very large cross-root group on Linux."""

import argparse
import hashlib
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import line, seal
from duplicates_bench import ROOTS, location


class Layout:
    def __init__(self, rows):
        self.rows = rows
        self.large = rows // 3
        self.small = rows // 5 + 1
        self.cycles, self.tail = divmod(rows - self.large - 1, self.small)

    def group(self, index):
        # One singleton counts toward the inventory totals only. Every
        # third path shares a signature, and all others cycle through a
        # set of smaller groups with members far apart in the inventory.
        if index == 0:
            return self.small + 1
        if index % 3 == 2:
            return 0
        ordinal = index - index // 3 - 1
        return 1 + ordinal % self.small

    def copies(self, group):
        if group == 0:
            return self.large
        if group > self.small:
            return 1
        return self.cycles + int(group <= self.tail)


def signature(group):
    data = f"artifact-{group:08d}".encode("ascii") + b"x" * (group % 17)
    return dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())


def inventory(plan):
    for i in range(plan.rows):
        yield line(dict(**location(i, plan.rows), kind="file", mode="0644" if i % 2 else "0600",
                        **signature(plan.group(i))))


def details(plan):
    # Membership counts come from the layout arithmetic. No group needs
    # a list of paths, even when it spans dozens of sorted batches.
    for i in range(plan.rows):
        group = plan.group(i)
        copies = plan.copies(group)
        if copies > 1:
            yield line(dict(schema="pathquill.duplicate.v1", **location(i, plan.rows),
                            **signature(group), copies=copies))


def summary(plan):
    total = extra = 0
    for group in range(plan.small + 2):
        size = 17 + group % 17
        copies = plan.copies(group)
        total += size * copies
        extra += size * (copies - 1)
    return line(dict(schema="pathquill.duplicates.v1", files=plan.rows, bytes=total,
                     groups=plan.small + 1, duplicate_paths=plan.rows - 1,
                     extra_paths=plan.rows - plan.small - 2, extra_bytes=extra))


def verify(path, plan, compact):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("expected a private regular report with mode 0600")
    if set(path.parent.iterdir()) != {path}:
        raise SystemExit("unexpected files left beside the report")
    expected = (summary(plan),) if compact else details(plan)
    seen = 0
    with path.open("rb") as report:
        for seen, row in enumerate(expected, 1):
            if report.read(len(row)) != row:
                raise SystemExit(f"duplicate report differs at row {seen:,}")
        if report.read(1) or seen != (1 if compact else plan.rows - 1):
            raise SystemExit("unexpected row count or trailing report bytes")
    return info.st_size


def measure(binary, home, output, plan, batch, limit_mib, compact):
    args = [binary, "duplicates", "inventory", "--output", output, "--check"]
    if batch:
        args.extend(("--chunk-entries", str(batch)))
    if compact:
        args.append("--summary")

    def limits():
        signal.alarm(600)
        if limit_mib:
            cap = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL,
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
    size = verify(output, plan, compact)
    method = "batched" if batch else "ordinary"
    report = "summary" if compact else "detail"
    print(f"{method:9} {report:8} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
          f"exit 1   {size:,} saved bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=180000, help="regular files (default 180000)")
    parser.add_argument("--chunk-entries", type=int, default=2048, help="batch size (default 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    parser.add_argument("--also-summary", action="store_true", help="also check saved totals")
    parser.add_argument("--also-ordinary", action="store_true", help="also run without batching")
    args = parser.parse_args()
    if not 16 <= args.rows <= 300000 or not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 16–300000 files and 1–1000000 chunk entries")
    if not 0 <= args.limit_mib <= 32768:
        parser.error("use 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-external-duplicates-") as tmp:
        home = Path(tmp).resolve()
        plan = Layout(args.rows)
        header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[],
                      entries=plan.rows)
        seal(home / "inventory", header, inventory(plan))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{plan.rows:,} files, {plan.small + 1:,} groups, largest group {plan.large:,}, "
              f"batches of {args.chunk_entries:,}, child address space cap {cap}", flush=True)
        batches = (args.chunk_entries, None) if args.also_ordinary else (args.chunk_entries,)
        for batch in batches:
            for compact in ((False, True) if args.also_summary else (False,)):
                with tempfile.TemporaryDirectory(prefix="saved-", dir=home) as folder:
                    output = Path(folder) / "report.ndjson"
                    measure(binary, home, output, plan, batch, args.limit_mib, compact)
        if set(home.iterdir()) != {home / "inventory"}:
            raise SystemExit("unexpected files left in the working directory")
        print(f"PASS  {plan.rows - 1:,} grouped paths, exact copy counts, private mode 0600 output")


if __name__ == "__main__":
    main()

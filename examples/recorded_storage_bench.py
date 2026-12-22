"""Measure batched growth and duplicate queries at a sealed recording cutoff on Linux."""

import argparse
from pathlib import Path
import tempfile

from chain_bench import fields, line, seal
from duplicates_bench import location
from external_duplicates_bench import Layout, signature
from recorded_diff_bench import measure
from seal_bench import expected_seal
from through_scan_bench import scan


def leaf(index, rows):
    # Each directory contains one selected regular file. The final
    # directory name is a raw byte, so append the suffix in hex there.
    key = location(index, rows)
    if key["path"] is None:
        key["path_hex"] += b"/build.dat".hex()
    else:
        key["path"] += "/build.dat"
    return key


def records(plan, version, patch=False):
    for i in range(plan.rows):
        row = leaf(i, plan.rows)
        if version == 1 and i % 4 == 3:
            if patch:
                yield line(dict(**row, op="drop"))
            continue
        if patch:
            row["op"] = "put"
        if version == 1:
            # Some old shared contents shrink, others grow. The third
            # class changes digest but keeps exactly its scan-8 size.
            if i % 4 == 0:
                data = b"x" * 8
            elif i % 4 == 1:
                data = b"y" * 64
            else:
                data = b"z" * signature(plan.group(i))["size"]
            row.update(fields(data))
        elif version == 2:
            row.update(kind="file", mode="0600" if i % 2 else "0644",
                       **signature(plan.group(i)))
        else:
            # Base and scan 11 have distinct content at every path.
            row.update(fields(f"release-{i:09d}".encode("ascii")))
        yield line(row)


def recording(home, plan):
    directory = home / "recording"
    directory.mkdir(mode=0o700)
    header = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                  include=["**/*.dat"], exclude=[], entries=plan.rows)
    previous = base = seal(directory / "base.pq", header, records(plan, 0))
    for version in (1, 2, 3):
        count = plan.rows - plan.rows // 4 if version == 1 else plan.rows
        target = base if version == 3 else seal(None, dict(header, entries=count),
                                                records(plan, version))
        delta = dict(schema="pathquill.delta.v1", base=previous, target=target, changes=plan.rows)
        seal(directory / f"step-{scan(version):020d}.delta", delta, records(plan, version, patch=True))
        previous = target
    (home / "prefix.seal").write_bytes(expected_seal(directory, 2))


def growth(plan):
    # Use size arithmetic independent of the serialized input metadata.
    for i in range(plan.rows):
        if i % 4 == 2:
            continue
        old = (8, 64, 0, 0)[i % 4]
        new = 17 + plan.group(i) % 17
        yield line(dict(schema="pathquill.growth.v1", **location(i, plan.rows), depth=1,
                        files_before=int(old != 0), files_after=1, bytes_before=old,
                        bytes_after=new, bytes_delta=new - old))


def duplicates(plan):
    # Index zero is the only singleton at scan 8. The largest group
    # contains every third path, with copies split across both roots.
    for i in range(1, plan.rows):
        group = plan.group(i)
        yield line(dict(schema="pathquill.duplicate.v1", **leaf(i, plan.rows),
                        **signature(group), copies=plan.copies(group)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=60000, help="paths at scan 8 (default 60000)")
    parser.add_argument("--chunk-entries", type=int, help="batch size (default up to 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 16 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 16–200000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    batch = args.chunk_entries or min(2048, max(1, args.rows // 32))
    plan = Layout(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-storage-") as tmp:
        home = Path(tmp).resolve()
        recording(home, plan)
        members = set((home / "recording").iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{plan.rows:,} paths at scan 8, three dense deltas, batches of {batch:,}, "
              f"child address space cap {cap}", flush=True)
        common = ("--recording", "recording", "--chunk-entries", str(batch))
        prefix = (*common, "--through-scan", "10", "--expect-seal", "prefix.seal")
        # The shared wait4 runner adds --stream-steps, --output and --check.
        measure(binary, home, args.limit_mib, "growth 5 to 8", (*prefix, "--after-scan", "7"),
                growth(plan), 1, query="growth")
        measure(binary, home, args.limit_mib, "duplicates 8", prefix,
                duplicates(plan), 1, query="duplicates")
        measure(binary, home, args.limit_mib, "duplicates 11", common, (), 0, query="duplicates")
        if set(home.iterdir()) != {home / "recording", home / "prefix.seal"} or \
                set((home / "recording").iterdir()) != members:
            raise SystemExit("unexpected files left after recorded queries")
        changed = plan.rows - len(range(2, plan.rows, 4))
        print(f"PASS  {changed:,} changed directories, {plan.rows - 1:,} duplicate paths in "
              f"{plan.small + 1:,} groups, zero duplicate paths after rollback")


if __name__ == "__main__":
    main()

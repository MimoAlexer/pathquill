"""Check streamed top histories, an external ranking and a prefiltered scan window."""

import argparse
from itertools import islice
from pathlib import Path
import tempfile

from chain_bench import line, run, seal
from external_growth_bench import layout
from recorded_diff_bench import measure
from stream_steps_bench import metadata
from through_scan_bench import scan


def key(root, count, i):
    # Reuse the same names across roots. The two invalid UTF-8 names
    # bracket the ordinary paths in raw byte order and tie at the top.
    if i == 0 or i == count - 1:
        return dict(root=root, path=None, path_hex="61ff" if i == 0 else "ff")
    return dict(root=root, path=f"entry-{i:09d}")


def edits(count, i):
    return 5 if i % 8192 == 0 or i == count - 1 else 1 + i % 4


def records(roots, step, patch=False):
    for root, count in roots:
        for i in range(count):
            last = edits(count, i)
            if patch and step > last:
                continue
            row = key(root, count, i)
            if patch:
                row["op"] = "put"
            # Some paths finish by returning to their first observation
            # after the baseline. This affects net status inside the window.
            version = min(step, last)
            if version == last and last >= 3 and i % 3 == 0:
                version = 1
            yield line(dict(**row, **metadata(version, i)))


def recording(home, roots):
    directory = home / "recording"
    directory.mkdir(mode=0o700)
    header = dict(schema="pathquill.snapshot.v1", roots=[root for root, _ in roots],
                  include=[], exclude=[], entries=sum(n for _, n in roots))
    base = seal(directory / "base.pq", header, records(roots, 0))
    for step in range(1, 6):
        target = seal(None, header, records(roots, step))
        changes = sum(edits(n, i) >= step for _, n in roots for i in range(n))
        delta = dict(schema="pathquill.delta.v1", base=base, target=target, changes=changes)
        seal(directory / f"step-{scan(step):020d}.delta", delta, records(roots, step, True))
        base = target


def ranked(roots, window=False):
    # Enumerate tied scores directly. No report or reconstructed inventory
    # is collected or sorted by the Python oracle.
    for changes in ((3, 2) if window else (5, 4, 3, 2, 1)):
        for root, count in roots:
            for i in range(count):
                if window:
                    # Only zulu entry-* names not ending in 7 survive.
                    # From scans 5 to 14 the five-edit paths have three
                    # changes. Other qualifying names must not revert.
                    if root != "zulu" or not 0 < i < count - 1 or i % 10 == 7:
                        continue
                    if i % 8192 == 0:
                        if changes != 3:
                            continue
                    elif i % 4 != changes or i % 3 == 0:
                        continue
                    before, after = 1, changes + 1
                else:
                    if changes != edits(count, i):
                        continue
                    before = 0
                    after = 1 if changes >= 3 and i % 3 == 0 else changes
                yield line(dict(schema="pathquill.history.v1", **key(root, count, i),
                                first_step=1, last_step=changes, changes=changes,
                                added=0, removed=0, modified=changes, replaced=0,
                                net="modified", before=metadata(before, i), after=metadata(after, i)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=50000, help="base paths (default 50000)")
    parser.add_argument("--chunk-entries", type=int, help="batch size for the near-full ranking")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 64 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 64–200000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    roots = layout(args.rows)
    batch = args.chunk_entries or min(1024, args.rows // 32)
    dense = args.rows - args.rows // 32
    subset = args.rows // 6
    with tempfile.TemporaryDirectory(prefix="pq-history-rank-") as tmp:
        home = Path(tmp).resolve()
        recording(home, roots)
        members = set((home / "recording").iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} paths, five recorded steps, batches of {batch:,}, "
              f"child address space cap {cap}", flush=True)
        common = ("--recording", "recording", "--most-changed")
        print("top 7 stdout    ", end=" ", flush=True)
        top = run(binary, home, args.limit_mib, "history", *common, "7", "--stream-steps")
        if top != b"".join(islice(ranked(roots), 7)):
            raise SystemExit("incorrect top seven histories")

        # Split a large tie at one change, with more candidates than a batch.
        options = (*common, str(dense), "--chunk-entries", str(batch))
        measure(binary, home, args.limit_mib, f"external {dense:,}", options,
                islice(ranked(roots), dense), 1, query="history")
        window = (*common, str(subset), "--after-scan", "7", "--through-scan", "16",
                  "--label", "zulu", "--only", "entry-*", "--omit", "*7",
                  "--net", "modified", "--min-changes", "2")
        measure(binary, home, args.limit_mib, "filtered window", window,
                islice(ranked(roots, True), subset), 1, query="history")
        if set(home.iterdir()) != {home / "recording"} or set((home / "recording").iterdir()) != members:
            raise SystemExit("unexpected files left after ranking")
        print("PASS  exact global ties, raw names, and path selection before ranking")


if __name__ == "__main__":
    main()

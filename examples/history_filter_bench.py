"""Measure selective history filtering after dense edits and a partial rollback."""

import argparse
import json
from pathlib import Path
import tempfile

from chain_bench import line, seal
from history_by_step_bench import measure as measure_steps
from history_window_bench import measure as measure_saved
from stream_steps_bench import fixtures, location, metadata
from through_scan_bench import scan


FILTER = ("--recording", "recording", "--net", "restored", "--net", "transient",
          "--min-changes", "4")


def recording(home, rows):
    base, steps, _, receipt = fixtures(home, rows, save_expected=False)
    directory = home / "recording"
    directory.mkdir(mode=0o700)
    base.rename(directory / "base.pq")

    def path(index):
        return directory / f"step-{scan(index):020d}.delta"

    for i, step in enumerate(steps, 1):
        step.rename(path(i))
    current = json.loads(receipt)["target"]
    seal(path(4), dict(schema="pathquill.delta.v1", base=current, target=current, changes=0), ())

    # Return every 64th original and the deleted/reinserted middle key
    # to the baseline. Give all other original keys another new version.
    def final(i):
        restored = i % 64 == 1 or i == rows // 2 + 1
        return metadata(0 if restored else 4, i)

    header = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                  include=[], exclude=[], entries=rows)
    target = seal(None, header, (line(dict(**location(rows, i), **final(i)))
                                 for i in range(1, rows + 1)))

    def edits():
        # All four additions disappear. The final raw-byte path is the
        # only transient with just two changes, below the requested four.
        for i in range(rows + 4):
            key = location(rows, i)
            if 1 <= i <= rows:
                yield line(dict(**key, op="put", **final(i)))
            else:
                yield line(dict(**key, op="drop"))

    delta = dict(schema="pathquill.delta.v1", base=current, target=target, changes=rows + 4)
    seal(path(5), delta, edits())


def counts(rows):
    middle = rows // 2 + 1
    left = len(range(1, middle, 64))
    right = len(range(1, rows + 1, 64)) - left + int(middle % 64 != 1)
    return left, right


def details(rows):
    middle = rows // 2 + 1
    selected = {0, middle, rows + 1, rows + 2, *range(1, rows + 1, 64)}
    for i in sorted(selected):
        original = metadata(0, i) if 1 <= i <= rows else None
        # The middle key disappears once. The leading and penultimate
        # transient names each go through two complete add/remove cycles.
        cycles = 2 if i in (0, rows + 2) else int(i in (middle, rows + 1))
        yield line(dict(schema="pathquill.history.v1", **location(rows, i),
                        first_step=1, last_step=5, changes=4, added=cycles, removed=cycles,
                        modified=4 - 2 * cycles, replaced=0,
                        net="restored" if original else "transient", before=original, after=original))


def summaries(rows):
    a, z = counts(rows)
    for label, restored, transient in (("alpha", a, 1), ("idle", 0, 0), ("zulu", z, 2)):
        paths = restored + transient
        yield line(dict(schema="pathquill.history-summary.v1", root=label, snapshots=6,
                        paths=paths, changes=4 * paths, added=2 * transient, removed=2 * transient,
                        modified=4 * restored, replaced=0, net_changes=0,
                        restored=restored, transient=transient))


def by_step(rows, shorter=False):
    a, z = counts(rows)
    quiet = (0, 0, 0)
    # Additions, removals and modifications of the matched paths only.
    alpha = ((1, 0, a), (0, 1, a), (1, 0, a), quiet, (0, 1, a))
    zulu = ((2, 1, z - 1), (1, 1, z), (1, 0, z + 1), quiet, (0, 2, z))
    sizes = (17, 18, 19, 20, 20, 17)
    start = 1 if shorter else 0
    for i in range(start, 5):
        for label, values in (("alpha", alpha[i]), ("idle", quiet), ("zulu", zulu[i])):
            # After skipping scan 5 no path can accumulate four changes.
            added, removed, modified = quiet if shorter else values
            before = (removed + modified) * sizes[i]
            after = (added + modified) * sizes[i + 1]
            yield line(dict(schema="pathquill.history-step.v1", step=i + 1 - start,
                            scan=scan(i + 1), root=label, changes=added + removed + modified,
                            added=added, removed=removed, modified=modified, replaced=0,
                            files_delta=added - removed, bytes_delta=after - before))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=60000, help="base paths (default 60000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 2 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 2–200000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-filter-") as tmp:
        home = Path(tmp).resolve()
        recording(home, args.rows)
        restored = sum(counts(args.rows))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows + 4:,} active paths, {4 * args.rows + 14:,} edits, "
              f"{restored + 3:,} matching histories, child address space cap {cap}", flush=True)
        # Both shared wait4 runners enforce --stream-steps and --check.
        measure_saved(binary, home, args, "detail", FILTER, details(args.rows))
        measure_saved(binary, home, args, "summary", (*FILTER, "--summary"), summaries(args.rows))
        measure_steps(binary, home, args.limit_mib, "by step", FILTER, b"".join(by_step(args.rows)), 1)
        shorter = (*FILTER, "--after-scan", str(scan(1)))
        measure_steps(binary, home, args.limit_mib, "short window", shorter,
                      b"".join(by_step(args.rows, shorter=True)), 0)
        print(f"PASS  {restored:,} restored and three transient paths, "
              f"{4 * (restored + 3):,} matching changes and an empty shorter window")


if __name__ == "__main__":
    main()

"""Compare path and chronological transition reports, including filtered scan windows."""

import argparse
from pathlib import Path
import tempfile

from history_transitions_bench import all_changes, recording, transition
from recorded_diff_bench import measure
from stream_steps_bench import location, metadata
from through_scan_bench import scan


def observation(rows, i, step):
    # Step 4 is quiet. Step 5 restricts permissions without changing content.
    middle = rows // 2 + 1
    if step == 0:
        return metadata(0, i) if 1 <= i <= rows else None
    if step == 1:
        return metadata(1, i) if i not in (middle, rows + 3) else None
    if step == 2:
        return metadata(2, i) if 1 <= i <= rows + 1 else None
    if step <= 4:
        return metadata(3, i)
    if step == 5:
        return dict(metadata(3, i), mode="0600")
    if 1 <= i <= rows and i != middle:
        return metadata(1 if i % 64 == 1 else 4, i)
    return None


def chronological(rows):
    # The fixture's consecutive numeric indices already follow root and
    # raw path order, ending in the single non-UTF-8 name under zulu.
    for step in (1, 2, 3, 5, 6):
        for i in range(rows + 4):
            before, after = observation(rows, i, step - 1), observation(rows, i, step)
            if before != after:
                yield transition(location(rows, i), step, scan(step), before, after)


def selected_indices(rows, rollback):
    middle = rows // 2 + 1
    if rollback:
        # The middle key is transient, while every 64th survivor returns
        # to scan 5. The raw-byte transient has only three changes.
        yield from sorted({middle, *range(1, rows + 1, 64)})
    else:
        for i in range(1, rows + 1):
            if i != middle and i % 64 != 1 and i % 10 != 7:
                yield i


def window(rows, rollback):
    # Scan 5 is now the baseline. Count the permission change toward the
    # four-change minimum, then hide it and the final transient removal.
    for local, absolute in ((1, 2), (2, 3), (5, 6)):
        for i in selected_indices(rows, rollback):
            after = observation(rows, i, absolute)
            if after is not None:
                before = observation(rows, i, absolute - 1)
                yield transition(location(rows, i), local, scan(absolute), before, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=15000, help="base paths (default 15000)")
    parser.add_argument("--chunk-entries", type=int, help="batch size for external step ordering")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 64 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 64–200000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    rows = args.rows
    batch = args.chunk_entries or min(1024, rows // 32)
    with tempfile.TemporaryDirectory(prefix="pq-transition-order-") as tmp:
        home = Path(tmp).resolve()
        recording(home, rows)
        directory = home / "recording"
        members = set(directory.iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{rows:,} base paths, six steps, batches of {batch:,}, "
              f"child address space cap {cap}", flush=True)

        def check(label, flags, expected):
            options = ("--recording", "recording", "--transitions", "--order", *flags)
            measure(binary, home, args.limit_mib, label, options, expected, 1, query="history")

        chunks = ("--chunk-entries", str(batch))
        filters = ("step", "--after-scan", "7", "--through-scan", "20",
                   "--min-changes", "4", "--event", "modified", "--ignore-mode")
        rollback = (*filters, "--net", "restored", "--net", "transient", "--event", "added")
        edited = (*filters, "--net", "modified", "--omit", "*7", *chunks)
        check("path", ("path",), all_changes(rows))
        check("step batched", ("step", *chunks), chronological(rows))
        check("step rollback", rollback, window(rows, True))
        check("step edited", edited, window(rows, False))
        if set(home.iterdir()) != {directory} or set(directory.iterdir()) != members:
            raise SystemExit("unexpected files left after chronological reports")
        small = 3 * sum(1 for _ in selected_indices(rows, True)) - 1
        large = 3 * sum(1 for _ in selected_indices(rows, False))
        print(f"PASS  {5 * rows + 18:,} transitions in each order, "
              f"{small:,} rollback events and {large:,} selected edits in the window")


if __name__ == "__main__":
    main()

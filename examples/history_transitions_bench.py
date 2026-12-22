"""Check streamed path histories against all edits and a filtered rollback window."""

import argparse
import json
from pathlib import Path
import tempfile

from chain_bench import line, seal
from recorded_diff_bench import measure
from stream_steps_bench import fixtures, location, metadata
from through_scan_bench import scan


def recording(home, rows):
    base, steps, _, receipt = fixtures(home, rows, save_expected=False)
    directory = home / "recording"
    directory.mkdir(mode=0o700)
    base.rename(directory / "base.pq")

    def path(index):
        return directory / f"step-{scan(index):020d}.delta"

    for index, step in enumerate(steps, 1):
        step.rename(path(index))
    current = json.loads(receipt)["target"]
    seal(path(4), dict(schema="pathquill.delta.v1", base=current, target=current, changes=0), ())

    # Scan 17 changes only permissions. At scan 20, remove both the
    # additions and the first zulu key, and restore every 64th survivor
    # to its scan 5 value. All other survivors receive new contents.
    def records(index, delta):
        for i in range(rows + 4):
            key = location(rows, i)
            if index == 6 and (not 1 <= i <= rows or i == rows // 2 + 1):
                if delta:
                    yield line(dict(**key, op="drop"))
                continue
            if delta:
                key["op"] = "put"
            if index == 5:
                value = dict(metadata(3, i), mode="0600")
            else:
                value = metadata(1 if i % 64 == 1 else 4, i)
            yield line(dict(**key, **value))

    for index, entries in ((5, rows + 4), (6, rows - 1)):
        snapshot = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                        include=[], exclude=[], entries=entries)
        target = seal(None, snapshot, records(index, False))
        delta = dict(schema="pathquill.delta.v1", base=current, target=target, changes=rows + 4)
        seal(path(index), delta, records(index, True))
        current = target


def transition(key, step, number, before, after):
    event = "added" if before is None else "removed" if after is None else "modified"
    return line(dict(schema="pathquill.history-transition.v1", step=step, scan=number,
                     **key, event=event, before=before, after=after))


def all_changes(rows):
    # Derive each name's observations directly, independently of the delta files.
    middle = rows // 2 + 1
    for i in range(rows + 4):
        key = location(rows, i)
        base = metadata(0, i) if 1 <= i <= rows else None
        first = None if i in (middle, rows + 3) else metadata(1, i)
        second = metadata(2, i) if 1 <= i <= rows + 1 else None
        third = metadata(3, i)
        final = None if base is None or i == middle else first if i % 64 == 1 else metadata(4, i)
        states = (base, first, second, third, third, dict(third, mode="0600"), final)
        for step, (before, after) in enumerate(zip(states, states[1:]), 1):
            if before != after:
                yield transition(key, step, scan(step), before, after)


def selected(rows):
    # Scan 5 is the initial observation. Every qualifying history includes
    # the mode edit in its four changes. The raw ff name has only three.
    middle = rows // 2 + 1
    for i in sorted({middle, *range(1, rows + 1, 64)}):
        key = location(rows, i)
        initial = None if i == middle else metadata(1, i)
        second, third = metadata(2, i), metadata(3, i)
        yield transition(key, 1, 8, initial, second)
        yield transition(key, 2, 11, second, third)
        # Local step 3 was quiet, 4 changed only permissions. The deletion
        # at 5 for the transient middle key falls outside the event union.
        if i != middle:
            yield transition(key, 5, 20, dict(third, mode="0600"), initial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=30000, help="base paths (default 30000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 2 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 2–200000 rows and 0–32768 MiB")
    rows = args.rows
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-transitions-") as tmp:
        home = Path(tmp).resolve()
        recording(home, rows)
        inputs = set(home.iterdir())
        members = set((home / "recording").iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{rows:,} base paths, six recorded steps, three labels, "
              f"child address space cap {cap}", flush=True)
        full = ("--recording", "recording", "--transitions")
        window = (*full, "--after-scan", "7", "--through-scan", "20",
                  "--net", "restored", "--net", "transient", "--min-changes", "4",
                  "--event", "added", "--event", "modified", "--ignore-mode")
        modes = (*full, "--after-scan", "14", "--through-scan", "17", "--ignore-mode")
        measure(binary, home, args.limit_mib, "all transitions", full, all_changes(rows), 1,
                query="history")
        measure(binary, home, args.limit_mib, "selected window", window, selected(rows), 1,
                query="history")
        measure(binary, home, args.limit_mib, "mode only", modes, (), 0, query="history")
        if set(home.iterdir()) != inputs or set((home / "recording").iterdir()) != members:
            raise SystemExit("unexpected files left after history queries")
        restored = len(range(1, rows + 1, 64)) - int((rows // 2 + 1) % 64 == 1)
        print(f"PASS  {5 * rows + 18:,} total transitions, {3 * restored + 2:,} selected, "
              f"zero reported from {rows + 4:,} mode-only changes.")


if __name__ == "__main__":
    main()

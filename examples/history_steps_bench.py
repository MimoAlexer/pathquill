"""Measure history over sparse saved steps that ultimately return to the baseline."""

import argparse
import json
from pathlib import Path
import tempfile

from chain_bench import fields, fixtures, line, run, seal


def chain(home, rows):
    base, edits, _, receipt = fixtures(home, rows)
    # Insert an unchanged step in the middle. Later step numbers must include it.
    with edits[0].open("rb") as stream:
        first = json.loads(stream.readline())["target"]
    identity = home / "identity"
    seal(identity, dict(schema="pathquill.delta.v1", base=first, target=first, changes=0), [])

    # The original chain ends with one modified file and two additions.
    # Undo all three. The endpoint diff is empty, but the history is not.
    end = 2 * rows
    undo = home / "undo"
    operations = [
        dict(root="data", path="entry-000000000", op="put", **fields(b"A")),
        dict(root="data", path=f"entry-{end:09d}", op="drop"),
        dict(root="data", path=f"entry-{end + 1:09d}", op="drop"),
    ]
    header = dict(schema="pathquill.delta.v1", base=receipt["target"],
                  target=receipt["base"], changes=len(operations))
    seal(undo, header, map(line, operations))
    return base, [edits[0], identity, edits[1], edits[2], undo]


def expected(rows):
    # Direct timeline oracle for the four affected paths, independent of
    # the serialized operations and of any reconstructed snapshots.
    def path(index, first, last, added, removed, modified):
        original = fields(b"A") if index == 0 else None
        return line(dict(schema="pathquill.history.v1", root="data", path=f"entry-{index:09d}",
                         first_step=first, last_step=last, changes=added + removed + modified,
                         added=added, removed=removed, modified=modified, replaced=0,
                         net="restored" if original else "transient", before=original, after=original))

    detail = b"".join((
        path(0, 1, 5, 1, 1, 2),                       # edit, remove, add, restore
        path(2 * (rows // 2) + 1, 1, 3, 1, 1, 0),    # temporary middle file
        path(2 * rows, 3, 5, 1, 1, 1),               # append, edit, remove
        path(2 * rows + 1, 4, 5, 1, 1, 0),           # last addition, then removal
    ))
    summary = line(dict(schema="pathquill.history-summary.v1", root="data",
                        snapshots=6, paths=4, changes=11, added=4, removed=4, modified=3,
                        replaced=0, net_changes=0, restored=1, transient=3))
    return detail, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=150000, help="base entries (default 150000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-steps-") as tmp:
        home = Path(tmp).resolve()
        base, steps = chain(home, args.rows)
        flags = [value for step in steps for value in ("--step", step)]
        detail, summary = expected(args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base entries, {len(steps)} sparse steps, child address space cap {cap}")
        for label, options, wanted in (
            ("detail", (), detail),
            ("summary", ("--summary",), summary),
            ("no match", ("--only", "unrelated-*", "--check"), b""),
        ):
            print(f"{label:9}", end=" ", flush=True)
            actual = run(binary, home, args.limit_mib, "history", base, *flags, *options)
            if actual != wanted:
                raise SystemExit(f"unexpected {label} history bytes: {actual!r}")
        print("PASS  11 transitions, 1 restored path, 3 transient paths and no net changes")


if __name__ == "__main__":
    main()

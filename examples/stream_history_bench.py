"""Benchmark streaming history across dense saved steps and a complete rollback."""

import argparse
import json
from pathlib import Path
import stat
import tempfile

from chain_bench import line, run
from stream_squash_bench import branch
from stream_steps_bench import fixtures, location, metadata


def detail(rows, index):
    # Model each path's presence in the five inventories, independently
    # of the patch records. Adjacent present versions always differ.
    initial = 1 <= index <= rows
    present = (initial, index <= rows + 2 and index != rows // 2 + 1,
               1 <= index <= rows + 1, True, initial)
    pairs = list(zip(present, present[1:]))
    affected = [step for step, (a, b) in enumerate(pairs, 1) if a or b]
    original = metadata(0, index) if initial else None
    return line(dict(schema="pathquill.history.v1", **location(rows, index),
                     first_step=affected[0], last_step=affected[-1], changes=len(affected),
                     added=pairs.count((False, True)), removed=pairs.count((True, False)),
                     modified=pairs.count((True, True)), replaced=0,
                     net="restored" if initial else "transient", before=original, after=original))


def summary(rows):
    # Each addition has a matching removal. Under zulu the two modifications
    # skipped by the deleted middle key are balanced by two edits to a transient.
    def root(label, restored, transient, added):
        return line(dict(schema="pathquill.history-summary.v1", root=label, snapshots=5,
                         paths=restored + transient, changes=4 * restored + 2 * added,
                         added=added, removed=added, modified=4 * restored, replaced=0,
                         net_changes=0, restored=restored, transient=transient))

    left = rows // 2
    return root("alpha", left, 1, 2) + root("idle", 0, 0, 0) + root("zulu", rows - left, 3, 5)


def verify_detail(path, rows):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("expected a private regular history file with mode 0600")
    # Keep only one expected row. The last path needs the raw-byte hex field.
    with path.open("rb") as stream:
        for index in range(rows + 4):
            expected = detail(rows, index)
            if stream.read(len(expected)) != expected:
                raise SystemExit(f"history differs at record {index + 1:,}")
        if stream.read(1):
            raise SystemExit("unexpected trailing history bytes")
    return info.st_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=100000, help="base paths (default 100000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-stream-history-") as tmp:
        home = Path(tmp).resolve()
        base, steps, _, raw = fixtures(home, args.rows, save_expected=False)
        last, _, _ = branch(home, args.rows, json.loads(raw), rollback=True)
        inputs = set(home.iterdir())
        flags = [word for path in [*steps, last] for word in ("--step", path)]
        flags.append("--stream-steps")
        output = home / "history.ndjson"
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, {4 * args.rows + 14:,} transitions, "
              f"five observations, child address space cap {cap}", flush=True)

        # Each common wait4 measurement excludes generation and Python checks.
        print("detail   ", end="", flush=True)
        if run(binary, home, args.limit_mib, "history", base, *flags, "--output", output):
            raise SystemExit("history --output wrote to stdout")
        size = verify_detail(output, args.rows)
        print("summary  ", end="", flush=True)
        result = run(binary, home, args.limit_mib, "history", base, *flags, "--summary")
        if result != summary(args.rows):
            raise SystemExit(f"unexpected summary bytes {result!r}")
        if set(home.iterdir()) != inputs | {output}:
            raise SystemExit("unexpected files left after streaming history")
        print(f"PASS  {args.rows + 4:,} exact rows, {size:,} bytes, mode 0600. "
              f"Three summaries confirm {args.rows:,} restored and four transient paths.")


if __name__ == "__main__":
    main()

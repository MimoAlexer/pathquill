"""Compare dense streaming squash with direct endpoint deltas, including a full rollback."""

import argparse
import json
from pathlib import Path
import tempfile

from chain_bench import check_output, line, run, seal
from stream_steps_bench import fixtures, location, metadata


def fourth_step(rows, rollback):
    # The shared third inventory contains every key 0..rows+3. Both
    # branches change every key again, for exactly the same workload size.
    if rollback:
        drops = {0, rows + 1, rows + 2, rows + 3}
        version = 0
    else:
        drops = {rows // 2 + 1, rows + 1, rows + 2}
        version = 4
    for index in range(rows + 4):
        row = location(rows, index)
        if index in drops:
            row.update(op="drop")
        else:
            row.update(op="put", **metadata(version, index))
        yield line(row)


def endpoint(rows, delta):
    # Independent endpoint recipe. Relative to the original keys 1..rows,
    # insert a leading and raw-byte trailing name, remove one middle file
    # and modify all survivors. Temporary keys rows+1 and rows+2 disappear.
    def put(index):
        row = location(rows, index)
        if delta:
            row["op"] = "put"
        return line(dict(**row, **metadata(4, index)))

    yield put(0)
    for index in range(1, rows + 1):
        if index == rows // 2 + 1:
            if delta:
                yield line(dict(**location(rows, index), op="drop"))
        else:
            yield put(index)
    yield put(rows + 3)


def branch(folder, rows, receipt, rollback):
    base = receipt["base"]
    if rollback:
        target, count, edits = base, 0, ()
    else:
        snapshot = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                        include=[], exclude=[], entries=rows + 1)
        target = seal(None, snapshot, endpoint(rows, delta=False))
        count, edits = rows + 2, endpoint(rows, delta=True)

    last = folder / "last"
    expected = folder / "expected-delta"
    step = dict(schema="pathquill.delta.v1", base=receipt["target"], target=target,
                changes=rows + 4)
    seal(last, step, fourth_step(rows, rollback))
    direct = dict(schema="pathquill.delta.v1", base=base, target=target, changes=count)
    seal(expected, direct, edits)
    return last, expected, count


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
    with tempfile.TemporaryDirectory(prefix="pq-stream-squash-") as tmp:
        home = Path(tmp).resolve()
        base, steps, _, raw = fixtures(home, args.rows)
        receipt = json.loads(raw)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, {4 * args.rows + 14:,} operations in each four-step "
              f"chain, child address space cap {cap}", flush=True)
        for label, rollback in (("dense", False), ("rollback", True)):
            with tempfile.TemporaryDirectory(prefix=label + "-", dir=home) as work:
                folder = Path(work)
                last, expected, count = branch(folder, args.rows, receipt, rollback)
                actual = folder / "squashed"
                print(f"{label:9}", end=" ", flush=True)
                # Linux wait4 measures only squash. The oracle and the CLI
                # each stream their output to a separate private destination.
                if run(binary, folder, args.limit_mib, "squash", base, *steps, last,
                       "--output", actual, "--stream-steps"):
                    raise SystemExit("saved squash wrote to stdout")
                check_output(expected, actual)
                if set(folder.iterdir()) != {last, expected, actual}:
                    raise SystemExit("unexpected files left after streaming squash")
                print(f"PASS  {count:,} net operations, {actual.stat().st_size:,} exact bytes, "
                      "mode 0600", flush=True)


if __name__ == "__main__":
    main()

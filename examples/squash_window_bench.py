"""Measure streamed recording squash in both directions and across a complete rollback."""

import argparse
from pathlib import Path
import tempfile

from chain_bench import check_output, line, run, seal
from history_window_bench import PREFIX, WINDOW, recording
from stream_steps_bench import location, metadata
from through_scan_bench import scan


def endpoint(rows, version, *, edits=False):
    # Version 0 is the base. Scan 5 lacks the first zulu name and the raw
    # final name. Both scans 11 and 20 contain every key at version 3.
    for i in range(rows + 4):
        if version == 0:
            present = 1 <= i <= rows
        elif version == 1:
            present = i not in (rows // 2 + 1, rows + 3)
        else:
            present = True
        key = location(rows, i)
        if present:
            if edits:
                key["op"] = "put"
            yield line(dict(**key, **metadata(version, i)))
        elif edits:
            yield line(dict(**key, op="drop"))


def digests(rows):
    # Hash complete inventories directly, without applying the input patches.
    result = {}
    for version, count in ((0, rows), (1, rows + 2), (3, rows + 4)):
        header = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                      include=[], exclude=[], entries=count)
        result[version] = seal(None, header, endpoint(rows, version))
    return result


def expected(path, rows, hashes, before, after):
    # Every nonempty case compares a complete version 3 inventory with
    # a smaller inventory whose surviving names all have different content.
    count = 0 if before == after else rows + 4
    delta = dict(schema="pathquill.delta.v1", base=hashes[before], target=hashes[after],
                 changes=count)
    seal(path, delta, endpoint(rows, after, edits=True) if count else ())
    return count


def cases():
    # Bounds in the gaps select scans 5, 11 and 20. The seal includes
    # all six steps through scan 20, omitting the later rewrite at 25.
    dense = (*PREFIX, "--after-scan", "7")
    yield "scan 5 to 20", dense, 1, 3
    yield "scan 20 to 5", (*dense, "--reverse"), 3, 1
    yield "rollback 11 to 20", WINDOW, 3, 3
    chain = ("recording/base.pq", *(f"recording/step-{scan(i):020d}.delta" for i in (1, 2, 3)))
    yield "scan 11 to base", (*chain, "--reverse"), 3, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=40000, help="base paths (default 40000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 2 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 2–200000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-squash-window-") as tmp:
        home = Path(tmp).resolve()
        recording(home, args.rows)
        hashes = digests(args.rows)
        inputs = set(home.iterdir())
        members = set((home / "recording").iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, seven recorded steps, three labels, "
              f"child address space cap {cap}", flush=True)
        for label, options, before, after in cases():
            with tempfile.TemporaryDirectory(dir=home) as work:
                folder = Path(work)
                oracle, output = folder / "expected.delta", folder / "saved.delta"
                count = expected(oracle, args.rows, hashes, before, after)
                print(f"{label:19}", end=" ", flush=True)
                if run(binary, home, args.limit_mib, "squash", *options,
                       "--stream-steps", "--output", output):
                    raise SystemExit("saved squash wrote to stdout")
                check_output(oracle, output)
                if set(folder.iterdir()) != {oracle, output}:
                    raise SystemExit("unexpected files beside squashed delta")
                print(f"PASS  {count:,} operations, {output.stat().st_size:,} exact bytes, "
                      "mode 0600", flush=True)
        if set(home.iterdir()) != inputs or set((home / "recording").iterdir()) != members:
            raise SystemExit("unexpected files left after squash")


if __name__ == "__main__":
    main()

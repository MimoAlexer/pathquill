"""Compare detailed and summary output for one settled watch poll on generated roots."""

import argparse
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import time

from chain_bench import fields, seal
from chunk_bench import PATTERN, compare, count, groups, line, payload, populate
from chunk_live_bench import states


ROOTS = ("data", "quiet")
ANCHOR = b"unchanged selected file"


def fixtures(home, rows):
    populate(home / "data", rows)
    (home / "quiet").mkdir()
    # Both roots have an unchanged selected file and a hidden edit. Only
    # data has accepted events, so the compact stream must have one row.
    for root in ROOTS:
        for name, data in (("anchor.dat", ANCHOR), ("hidden.dat", b"new hidden value")):
            path = home / root / name
            path.write_bytes(data)
            path.chmod(0o644)

    def baseline():
        for root in ROOTS:
            yield line(dict(root=root, path="anchor.dat", **fields(ANCHOR)))
            if root == "data":
                for name, old, _ in states(rows):
                    yield line(dict(root=root, path=name, **old))
            yield line(dict(root=root, path="hidden.dat", **fields(b"old")))

    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[PATTERN],
                  exclude=[], entries=rows + 4)
    seal(home / "base", header, baseline())
    with (home / "detail").open("xb") as out:
        for name, old, current in states(rows):
            out.write(line(dict(schema="pathquill.change.v1", scan=1, root="data",
                                path=name, event="modified", before=old, after=current)))

    # Derive totals from the fixture, independently of all detailed records.
    after = len(ANCHOR) + sum(count(rows, g) * len(payload(g)) for g in groups(rows))
    before = after + rows * len(b"before-")
    summary = dict(schema="pathquill.summary.v1", scan=1, root="data", changes=rows,
                   added=0, removed=0, modified=rows, replaced=0, moved=0,
                   files_before=rows + 1, files_after=rows + 1,
                   bytes_before=before, bytes_after=after, bytes_delta=after - before)
    (home / "summary").write_bytes(line(summary))


def measure(binary, home, mode, debounce_stats):
    command = [binary, "watch", "--root", "quiet=quiet", "--root", "data=data",
               "--from", "base", "--debounce-ms", "0", "--scans", "1", "--check",
               "--omit", "hidden.dat"]
    if mode == "summary":
        command.append("--summary")
    if debounce_stats:
        command.append("--debounce-stats")
    actual = home / "actual"
    with actual.open("wb") as out:
        start = time.perf_counter()
        proc = subprocess.run(command, cwd=home, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.PIPE, timeout=120)
        elapsed = (time.perf_counter() - start) * 1000
    if proc.returncode != 1 or proc.stderr != (debounce_stats or b"pathquill: ready\n"):
        raise SystemExit(f"{mode} expected diagnostics and exit 1, got {proc.returncode} {proc.stderr!r}")
    compare(home / mode, actual)
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=10000, help="visible edits (default 10000)")
    parser.add_argument("--rounds", type=int, default=6, help="timed pairs after warmup (default 6)")
    parser.add_argument("--debounce-stats", action="store_true", help="also verify per-poll counts")
    args = parser.parse_args()
    if not 1 <= args.rows <= 100000 or not 1 <= args.rounds <= 30:
        parser.error("use 1–100000 rows and 1–30 rounds")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-summary-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, args.rows)
        expected = None
        if args.debounce_stats:
            expected = line(dict(schema="pathquill.debounce.v1", scan=1, started=args.rows + 2,
                                 updated=0, canceled=0, pending=0, settled=args.rows + 2,
                                 forced=0, selected=args.rows))
            print(f"Checking {args.rows + 2:,} settled changes, including two hidden edits")
        modes = ("detail", "summary")
        times = {mode: [] for mode in modes}
        for pair in range(args.rounds + 1):
            for mode in (modes if pair % 2 == 0 else modes[::-1]):
                elapsed = measure(binary, home, mode, expected)
                if pair:  # The first verified pair is warmup only.
                    times[mode].append(elapsed)
        sizes = {mode: (home / mode).stat().st_size for mode in modes}
        print(f"{args.rows:,} accepted changes, {args.rounds} alternating timed pairs. "
              "Times include process startup, scanning and stdout writes.")
        for mode in modes:
            print(f"{mode:7}  {sizes[mode]:11,} bytes   median {median(times[mode]):9.2f} ms   exit 1")
        print(f"PASS  all bytes verified. Detail/summary byte ratio {sizes['detail'] / sizes['summary']:.2f}x.")


if __name__ == "__main__":
    main()

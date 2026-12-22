"""Benchmark ordinary recording verification and replay at inclusive scan cutoffs."""

import argparse
from pathlib import Path
import tempfile

from chain_bench import check_output, line
from recording_bench import NOFILE, fixtures, measure, snapshot, state


def scan(index):
    # The recording fixture starts at scan 5 and leaves larger gaps every seventh step.
    return 2 + 3 * index + 2 * (index // 7)


def cases(steps):
    prefix = max(1, steps // 10)
    yield "full chain", None, steps
    yield "baseline", 0, 0
    yield "before first", scan(1) - 1, 0
    yield "exact", scan(prefix), prefix
    yield "gap", scan(prefix + 1) - 1, prefix
    yield "after last", 2**64 - 1, steps


def run_case(binary, home, steps, label, cutoff, index):
    # Use the timeline formula directly. A short prefix still belongs to
    # the original long recording, so it must not get the final release file.
    files = state(index, steps)
    base = snapshot(None, state(0, steps))
    options = () if cutoff is None else ("--through-scan", str(cutoff))
    with tempfile.TemporaryDirectory(dir=home, prefix="result-") as tmp:
        expected = Path(tmp) / "expected.pq"
        output = Path(tmp) / "replayed.pq"
        target = snapshot(expected, files)
        receipt = line(dict(schema="pathquill.chain.v1", valid=True, deltas=index,
                            entries=len(files), base=base, target=target))
        marker = "unbounded" if cutoff is None else f"scan {cutoff}"
        print(f"{label} ({marker}, {index:,} selected steps)", flush=True)
        measure(binary, home, "verify", options, receipt)
        measure(binary, home, "replay", (*options, "--output", output), b"")
        check_output(expected, output)
        if set(Path(tmp).iterdir()) != {expected, output}:
            raise SystemExit("unexpected files left beside replay output")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--steps", type=int, default=1200, help="recorded deltas (default 1200)")
    args = parser.parse_args()
    if not 4 <= args.steps <= 20000:
        parser.error("use 4–20000 steps")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-through-scan-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, args.steps)
        print(f"{args.steps:,} saved steps, child RLIMIT_NOFILE {NOFILE}. "
              "All timings include inspection of the entire recording directory.", flush=True)
        for case in cases(args.steps):
            run_case(binary, home, args.steps, *case)

        # Keep every original file intact. A new member has a valid name
        # and a deliberately invalid body beyond the inclusive cutoff.
        last = scan(args.steps)
        tail = home / "recording" / f"step-{last + 1:020d}.delta"
        with tail.open("xb") as out:
            out.write(b"invalid unselected delta\n")
        run_case(binary, home, args.steps, "unselected bad tail", last, args.steps)
        print("PASS  exact receipts and private mode 0600 replays for all seven cases")


if __name__ == "__main__":
    main()

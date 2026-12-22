"""Compare a live check from three metadata deltas with replay followed by check."""

import argparse
import json
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import time

from chain_bench import fixtures, check_output


def expected_summary(rows):
    # The final state keeps rows - 1 one-byte files plus three known payloads.
    # An empty live root removes every file from that state.
    files = rows + 2
    total = rows - 1 + len(b"returned") + len(b"tail edit") + len(b"last")
    report = dict(schema="pathquill.summary.v1", root="data", changes=files,
                  added=0, removed=files, modified=0, replaced=0, moved=0,
                  files_before=files, files_after=0, bytes_before=total,
                  bytes_after=0, bytes_delta=-total)
    return json.dumps(report, separators=(",", ":")).encode("ascii") + b"\n"


def benchmark(binary, home, rows, runs):
    base, steps, expected, _ = fixtures(home, rows)
    if len(steps) != 3:
        raise SystemExit("expected the three-step chain fixture")
    (home / "live").mkdir()
    common = ("--root", "data=live", "--summary")
    options = [arg for step in steps for arg in ("--step", step)]
    wanted = expected_summary(rows)
    intermediate = expected.stat().st_size

    def timed(*args):
        start = time.perf_counter_ns()
        p = subprocess.run([binary, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=180)
        ms = (time.perf_counter_ns() - start) / 1e6
        status, output = (1, wanted) if args[0] == "check" else (0, b"")
        if p.returncode != status or p.stdout != output or p.stderr:
            raise SystemExit(f"{args[0]} expected status {status} and exact output, "
                             f"got {p.returncode}, stdout {p.stdout[:400]!r}, stderr {p.stderr[:400]!r}")
        return ms

    def direct():
        return timed("check", base, *options, *common)

    def replay_then_check():
        # Use a new destination each round. Validate only after both measured
        # processes to avoid warming the file with a separate reference read.
        with tempfile.TemporaryDirectory(prefix="replay-", dir=home) as tmp:
            target = Path(tmp) / "temporary.pq"
            replay_ms = timed("replay", base, *steps, "--output", target)
            check_ms = timed("check", target, *common)
            check_output(expected, target)
            return replay_ms + check_ms

    def already_replayed():
        return timed("check", expected, *common)

    cases = [("check --step", direct, 0), ("replay + check", replay_then_check, intermediate),
             ("check existing", already_replayed, 0)]
    timings = {name: [] for name, _, _ in cases}
    unit = "round" if runs == 1 else "rounds"
    print(f"{rows:,} base files, 3 deltas ({sum(p.stat().st_size for p in steps):,} bytes), "
          f"empty live root, {runs} {unit} in rotating order", flush=True)
    for i in range(runs):
        for j in range(len(cases)):
            name, measure, _ = cases[(i + j) % len(cases)]
            timings[name].append(measure())

    print("Method            Median CLI wall time    Intermediate bytes per run")
    for name, _, size in cases:
        print(f"{name:16} {median(timings[name]):16.2f} ms   {size:28,}")
    totals = json.loads(wanted)
    print(f"PASS  all checks reported {totals['removed']:,} removed files and "
          f"{totals['bytes_delta']:,} bytes of change. All replays matched byte for byte.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=25000, help="base files (default 25000)")
    parser.add_argument("--runs", type=int, default=3, help="rounds per method (default 3)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or args.runs < 1:
        parser.error("use 1–1000000 rows and at least one run")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-steps-") as tmp:
        benchmark(binary, Path(tmp).resolve(), args.rows, args.runs)


if __name__ == "__main__":
    main()

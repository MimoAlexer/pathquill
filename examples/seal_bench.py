"""Measure verification with and without a saved recording seal on Linux."""

import argparse
import hashlib
import os
from pathlib import Path
import resource
import signal
from statistics import median
import subprocess
import tempfile
import time

from chain_bench import check_output, line
from recording_bench import NOFILE, fixtures, snapshot, state
from through_scan_bench import scan


def expected_seal(directory, count):
    # Hash the fixture's known names in order and the exact stored header
    # bytes, including the checksum field and terminating line feed.
    digest = hashlib.sha256(b"pathquill.recording-seal.v1\n")
    for index in range(count + 1):
        name = "base.pq" if not index else f"step-{scan(index):020d}.delta"
        digest.update(name.encode("ascii") + b"\n")
        with (directory / name).open("rb") as stream:
            digest.update(stream.readline())
    return line(dict(schema="pathquill.recording-seal.v1", deltas=count,
                     last_scan=scan(count) if count else None, sha256=digest.hexdigest()))


def measure(binary, home, command, options, expected, status=0):
    def limits():
        signal.alarm(120)
        resource.setrlimit(resource.RLIMIT_NOFILE, (NOFILE, NOFILE))

    args = [binary, command, "--recording", "recording", *options]
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=limits) as child:
            _, raw, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(raw)
        elapsed = (time.perf_counter() - start) * 1000
        if child.returncode != status:
            err.seek(0)
            reason = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(f"{command} expected exit {status}, got {child.returncode}. {reason}")
        out.seek(0)
        if out.read(len(expected) + 1) != expected:
            raise SystemExit(f"unexpected {command} stdout")
    return elapsed, usage.ru_maxrss


def check_prefixes(binary, home, steps):
    base = snapshot(None, state(0, steps))
    middle = steps // 2
    for count, cutoff in ((0, 0), (middle, scan(middle + 1) - 1)):
        options = ("--through-scan", str(cutoff))
        wanted = expected_seal(home / "recording", count)
        measure(binary, home, "seal", options, wanted)
        reference = home / f"prefix-{count}.seal"
        reference.write_bytes(wanted)
        files = state(count, steps)
        receipt = line(dict(schema="pathquill.chain.v1", valid=True, deltas=count,
                            entries=len(files), base=base, target=snapshot(None, files)))
        measure(binary, home, "verify", (*options, "--expect-seal", reference), receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--steps", type=int, default=1200, help="recorded deltas (default 1200)")
    parser.add_argument("--rounds", type=int, default=4, help="timed pairs after warmup (default 4)")
    args = parser.parse_args()
    if not 4 <= args.steps <= 20000 or not 1 <= args.rounds <= 30:
        parser.error("use 4–20000 steps and 1–30 rounds")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-seal-") as tmp:
        home = Path(tmp).resolve()
        directory = home / "recording"
        receipt = fixtures(home, args.steps)
        check_prefixes(binary, home, args.steps)
        expected = home / "expected.seal"
        expected.write_bytes(expected_seal(directory, args.steps))
        saved = home / "saved.seal"
        elapsed, rss = measure(binary, home, "seal", ("--output", saved), b"")
        check_output(expected, saved)
        print(f"{args.steps:,} steps, {args.rounds} timed pairs, child RLIMIT_NOFILE {NOFILE}. "
              "Times include startup and full recording verification.", flush=True)
        print(f"seal --output           {elapsed:9.2f} ms   peak RSS {rss:,} KiB", flush=True)

        guarded = ("--expect-seal", saved)
        samples = {False: [], True: []}
        for pair in range(args.rounds + 1):
            for guard in ((False, True) if pair % 2 == 0 else (True, False)):
                result = measure(binary, home, "verify", guarded if guard else (), receipt)
                if pair:
                    samples[guard].append(result)
        for guard, data in samples.items():
            wall, peaks = zip(*data)
            label = "verify --expect-seal" if guard else "verify"
            print(f"{label:22} median {median(wall):9.2f} ms   peak RSS {max(peaks):,} KiB")

        # Shift an interior scan into a gap. The chain, order, step count
        # and last scan stay identical, but the old seal must now fail.
        number = scan(args.steps // 2)
        old = directory / f"step-{number:020d}.delta"
        old.rename(directory / f"step-{number + 1:020d}.delta")
        measure(binary, home, "verify", (), receipt)
        measure(binary, home, "verify", guarded, b"", status=2)
        print("PASS  base, gap and full seals verified. Renamed scan rejected only by guarded verify.")


if __name__ == "__main__":
    main()

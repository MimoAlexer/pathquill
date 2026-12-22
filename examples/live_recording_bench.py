"""Measure a streamed recording check against three generated empty roots on Linux."""

import argparse
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time

from chain_bench import check_output, line, seal
from stream_steps_bench import fixtures


ROOTS = ("alpha", "idle", "zulu")
SCANS = (4, 17, 302)
FILE_BYTES = len(b"v3/file-000000000xxx")


def prepare(home, rows):
    base, steps, _, _ = fixtures(home, rows, save_expected=False)
    recording = home / "recording"
    recording.mkdir(mode=0o700)
    base.rename(recording / "base.pq")
    # Gaps are legitimate. Place the newest delta first in creation order.
    for index in reversed(range(len(SCANS))):
        steps[index].rename(recording / f"step-{SCANS[index]:020d}.delta")
    for root in ROOTS:
        (home / root).mkdir()
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[], entries=0)
    seal(home / "expected.pq", header, [])


def expected_report(rows):
    # Final indexes are 0 through rows+3. Alpha ends at rows//2 and
    # zulu includes the final raw-byte path. Idle still gets a summary.
    alpha = rows // 2 + 1
    for root, count in zip(ROOTS, (alpha, 0, rows + 4 - alpha)):
        size = FILE_BYTES * count
        yield line(dict(schema="pathquill.summary.v1", root=root, changes=count,
                        added=0, removed=count, modified=0, replaced=0, moved=0,
                        files_before=count, files_after=0, bytes_before=size, bytes_after=0,
                        bytes_delta=-size))


def measure(binary, home, limit_mib, expected):
    def limits():
        signal.alarm(240)
        if limit_mib:
            cap = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    command = [binary, "check", "--recording", "recording", "--summary", "--stream-steps",
               "--chunk-entries", "2048", "--checkpoint", "checkpoint.pq"]
    for root in reversed(ROOTS):
        command.extend(("--root", f"{root}={root}"))
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=err, preexec_fn=limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = 1000 * (time.perf_counter() - start)
        print(f"check    {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode != 1:
            err.seek(0)
            reason = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(f"expected exit 1, got {child.returncode}. {reason}")
        out.seek(0)
        if out.read(len(expected) + 1) != expected:
            raise SystemExit("unexpected removal summary bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=50000, help="base paths (default 50000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-live-recording-") as tmp:
        home = Path(tmp).resolve()
        prepare(home, args.rows)
        expected = b"".join(expected_report(args.rows))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, {3 * args.rows + 10:,} operations across three deltas, "
              f"three empty live roots, child address space cap {cap}", flush=True)
        measure(binary, home, args.limit_mib, expected)
        check_output(home / "expected.pq", home / "checkpoint.pq")
        count = args.rows + 4
        print(f"PASS  {count:,} removals, {count * FILE_BYTES:,} bytes removed, "
              f"{len(expected):,} summary bytes and empty mode 0600 checkpoint verified")


if __name__ == "__main__":
    main()

"""Measure streamed endpoint differences across a dense Linux recording and a rollback."""

import argparse
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import line
from history_window_bench import PREFIX, WINDOW, counts, recording
from saved_queries_bench import verify
from stream_steps_bench import location, metadata


def detail(rows):
    # Scan 5 contains 0..rows+2 except the first zulu key. At scan 20
    # every key 0..rows+3 exists with version 3 metadata, since the sparse
    # rewrite at scan 14 was completely reversed. Scan 25 is out of range.
    absent = (rows // 2 + 1, rows + 3)
    for i in range(rows + 4):
        prior = None if i in absent else metadata(1, i)
        yield line(dict(schema="pathquill.change.v1", **location(rows, i),
                        event="added" if prior is None else "modified",
                        before=prior, after=metadata(3, i)))


def summary(rows):
    # The earlier endpoint pair (scans 5 and 8) restores the missing
    # middle key and removes the two extreme keys. Files grow by one byte.
    left = rows // 2
    for root, added, removed, modified in (
        ("alpha", 0, 1, left), ("idle", 0, 0, 0), ("zulu", 1, 1, rows - left)
    ):
        old, new = modified + removed, modified + added
        yield line(dict(schema="pathquill.summary.v1", root=root,
                        changes=added + removed + modified, added=added, removed=removed,
                        modified=modified, replaced=0, moved=0, files_before=old, files_after=new,
                        bytes_before=18 * old, bytes_after=19 * new, bytes_delta=19 * new - 18 * old))


def measure(binary, home, limit_mib, label, flags, expected, code, query="diff"):
    def limits():
        signal.alarm(300)
        if limit_mib:
            cap = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    # One result at a time. As in the history benchmarks, wait4 measures
    # the native process and Python validates the output after timing ends.
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        output = Path(tmp) / "report.ndjson"
        command = [binary, query, *flags, "--stream-steps", "--check", "--output", output]
        with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
            start = time.perf_counter()
            with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err, preexec_fn=limits) as child:
                _, raw, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(raw)
            elapsed = (time.perf_counter() - start) * 1000
            out.seek(0)
            err.seek(0)
            reason = err.read(4096)
            if child.returncode != code or out.read(1) or reason:
                raise SystemExit(f"{label} expected exit {code} and silent streams, "
                                 f"got {child.returncode} with stderr {reason!r}")
        mode = output.lstat().st_mode
        if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
            raise SystemExit("expected a private regular report with mode 0600")
        if set(Path(tmp).iterdir()) != {output}:
            raise SystemExit("unexpected files left beside the report")
        with output.open("rb") as report:
            size = verify(report, expected)
        print(f"{label:16} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {code}   {size:,} saved bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=50000, help="base paths (default 50000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 2 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 2–200000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-diff-") as tmp:
        home = Path(tmp).resolve()
        recording(home, args.rows)
        inputs = set(home.iterdir())
        members = set((home / "recording").iterdir())
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, seven recorded steps, three labels, "
              f"child address space cap {cap}", flush=True)
        dense = (*PREFIX, "--after-scan", "7")
        early = ("--recording", "recording", "--after-scan", "7", "--through-scan", "10",
                 "--summary")
        measure(binary, home, args.limit_mib, "detail 5 to 20", dense, detail(args.rows), 1)
        measure(binary, home, args.limit_mib, "summary 5 to 8", early, summary(args.rows), 1)
        measure(binary, home, args.limit_mib, "rollback 11 to 20", WINDOW, (), 0)
        if set(home.iterdir()) != inputs or set((home / "recording").iterdir()) != members:
            raise SystemExit("unexpected files left after recorded diff")
        restored = sum(n for _, n in counts(args.rows))
        print(f"PASS  {args.rows + 2:,} modified paths and two additions in detail. "
              f"Rolling back {restored:,} edits leaves an empty diff.")


if __name__ == "__main__":
    main()

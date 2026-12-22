"""Measure per-transition history for a dense recording with a complete rollback."""

import argparse
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time

from chain_bench import line
from stream_squash_bench import branch
from stream_steps_bench import fixtures


SCANS = (3, 19, 42, 1001, 30007)


def recording(home, rows):
    base, steps, _, receipt = fixtures(home, rows, save_expected=False)
    # Squashing a rollback yields a base-to-base identity. Put it first
    # so a quiet transition must still advance every later ordinal.
    last, identity, _ = branch(home, rows, json.loads(receipt), rollback=True)
    directory = home / "recording"
    directory.mkdir(mode=0o700)
    origin = base.rename(directory / "base.pq")
    deltas = [identity, *steps, last]
    paths = [directory / f"step-{scan:020d}.delta" for scan in SCANS]
    for i in reversed(range(len(paths))):
        deltas[i].rename(paths[i])
    return origin, paths


def expected(rows, recorded, idle_only=False):
    # Count keys from the five transitions rather than reading the patches.
    # The middle zulu path disappears, then returns. The third dense edit
    # adds two zulu paths including the last raw-byte name.
    a = rows // 2
    z = rows - a
    quiet = (0, 0, 0)
    # Each tuple gives additions, removals and modifications in that order.
    alpha = (quiet, (1, 0, a), (0, 1, a), (1, 0, a), (0, 1, a))
    zulu = (quiet, (2, 1, z - 1), (1, 1, z), (2, 0, z + 1), (0, 3, z))
    # Each present file in an inventory has the same logical size.
    sizes = (17, 17, 18, 19, 20, 17)
    for i, scan in enumerate(SCANS):
        roots = (("alpha", alpha[i]), ("idle", quiet), ("zulu", zulu[i]))
        for root, (added, removed, modified) in roots:
            if idle_only and root != "idle":
                continue
            before = (removed + modified) * sizes[i]
            after = (added + modified) * sizes[i + 1]
            yield line(dict(schema="pathquill.history-step.v1", step=i + 1,
                            scan=scan if recorded else None, root=root,
                            changes=added + removed + modified, added=added, removed=removed,
                            modified=modified, replaced=0, files_delta=added - removed,
                            bytes_delta=after - before))


def measure(binary, home, limit_mib, label, inputs, expected_bytes, code):
    def limits():
        signal.alarm(300)
        if limit_mib:
            size = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    command = [binary, "history", *inputs, "--by-step", "--stream-steps", "--check"]
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        print(f"{label:13} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode != code:
            err.seek(0)
            reason = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(f"{label} expected exit {code}, got {child.returncode}. {reason}")
        out.seek(0)
        if out.read(len(expected_bytes) + 1) != expected_bytes:
            raise SystemExit(f"{label} history step bytes differ")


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
    with tempfile.TemporaryDirectory(prefix="pq-history-by-step-") as tmp:
        home = Path(tmp).resolve()
        base, steps = recording(home, args.rows)
        explicit = [base, *(x for path in steps for x in ("--step", path))]
        session = ["--recording", base.parent]
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, {4 * args.rows + 14:,} edits across five steps, "
              f"child address space cap {cap}", flush=True)
        for label, inputs, recorded, quiet in (
            ("explicit", explicit, False, False),
            ("recording", session, True, False),
            ("idle root", [*session, "--label", "idle"], True, True),
        ):
            wanted = b"".join(expected(args.rows, recorded, quiet))
            measure(binary, home, args.limit_mib, label, inputs, wanted, int(not quiet))
        if set(home.iterdir()) != {base.parent} or set(base.parent.iterdir()) != {base, *steps}:
            raise SystemExit("unexpected files left after history")
        print("PASS  15 rows per full report and five quiet rows, including exact scan fields "
              "and signed file and byte changes")


if __name__ == "__main__":
    main()

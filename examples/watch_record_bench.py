"""Measure one resumed watch observation with and without recording its settled changes."""

import argparse
from collections import Counter
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import tempfile
import time

from chain_bench import check_output, fields, line, seal


STEP = "step-00000000000000000001.delta"


def payload(i):
    return f"artifact {i:07d}\n".encode("ascii") * 8


def states(rows):
    # Exactly one addition, a former symlink replaced by a regular file,
    # a rewrite every hundred files and one deletion at the end of the tree.
    for i in range(rows):
        data = payload(i)
        current = fields(data)
        old = current
        if i == 0:
            old = None
        elif i == 1:
            old = dict(kind="symlink", mode="0777", target="former-target")
        elif i % 100 == 2:
            old = fields(data + b"older build\n")
        yield f"module-{i:07d}.dat", old, current
    yield "retired.dat", fields(b"gone\n"), None


def fixtures(home, rows):
    tree = home / "tree"
    tree.mkdir()
    for i in range(rows):
        path = tree / f"module-{i:07d}.dat"
        path.write_bytes(payload(i))
        path.chmod(0o644)

    def inventory(live):
        for name, old, current in states(rows):
            value = current if live else old
            if value:
                yield line(dict(root="build", path=name, **value))

    header = dict(schema="pathquill.snapshot.v1", roots=["build"], include=[], exclude=[],
                  entries=rows)
    base = seal(home / "before", header, inventory(False))
    target = seal(None, header, inventory(True))
    edits = []
    counts = Counter()
    for name, old, current in states(rows):
        for side, value in (("before", old), ("after", current)):
            if value and value["kind"] == "file":
                counts["files_" + side] += 1
                counts["bytes_" + side] += value["size"]
        if old == current:
            continue
        row = dict(root="build", path=name)
        if current is None:
            counts["removed"] += 1
            row.update(op="drop")
        else:
            event = "added" if old is None else "replaced" if old["kind"] != "file" else "modified"
            counts[event] += 1
            row.update(op="put", **current)
        edits.append(line(row))
    patch = dict(schema="pathquill.delta.v1", base=base, target=target, changes=len(edits))
    seal(home / "expected.delta", patch, edits)
    summary = dict(schema="pathquill.summary.v1", scan=1, root="build", changes=len(edits),
                   added=counts["added"], removed=counts["removed"], modified=counts["modified"],
                   replaced=counts["replaced"], moved=0, files_before=counts["files_before"],
                   files_after=counts["files_after"], bytes_before=counts["bytes_before"],
                   bytes_after=counts["bytes_after"],
                   bytes_delta=counts["bytes_after"] - counts["bytes_before"])
    return line(summary), len(edits)


def measure(binary, home, folder, recording, expected):
    command = [binary, "watch", "--from", "before", "--root", "build=tree",
               "--scans", "1", "--debounce-ms", "0", "--summary"]
    if recording:
        command += ["--record-steps", folder]
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=err, preexec_fn=lambda: signal.alarm(120)) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        out.seek(0)
        err.seek(0)
        ready = err.read(4096)
        if child.returncode or ready != b"pathquill: ready\n":
            raise SystemExit(f"watch expected ready and exit 0, got {child.returncode} {ready!r}")
        if out.read(len(expected) + 1) != expected:
            raise SystemExit("unexpected watch summary")

    names = {"base.pq", STEP} if recording else set()
    if {item.name for item in folder.iterdir()} != names:
        raise SystemExit("unexpected recording contents or staging files")
    if recording:
        check_output(home / "before", folder / "base.pq")
        check_output(home / "expected.delta", folder / STEP)
    return elapsed, usage.ru_maxrss


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=10000, help="live files (default 10000)")
    parser.add_argument("--rounds", type=int, default=4, help="timed pairs after warmup (default 4)")
    args = parser.parse_args()
    if not 3 <= args.rows <= 100000 or not 1 <= args.rounds <= 30:
        parser.error("use 3–100000 rows and 1–30 rounds")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-record-") as tmp:
        home = Path(tmp).resolve()
        expected, edits = fixtures(home, args.rows)
        print(f"{args.rows:,} regular files, {edits:,} settled changes, {args.rounds} timed pairs. "
              "Timing includes startup and one observation, excluding fixture and oracle work.",
              flush=True)
        samples = {False: [], True: []}
        for pair in range(args.rounds + 1):
            for recording in ((False, True) if pair % 2 == 0 else (True, False)):
                # Each recorder receives a fresh, empty, private off-tree directory.
                with tempfile.TemporaryDirectory(prefix="recording-", dir=home) as work:
                    result = measure(binary, home, Path(work), recording, expected)
                    if pair:
                        samples[recording].append(result)
        for recording, data in samples.items():
            wall, rss = zip(*data)
            label = "--record-steps" if recording else "bare watch"
            print(f"{label:14} median {median(wall):9.2f} ms   peak child RSS {max(rss):,} KiB   exit 0")
        size = (home / "before").stat().st_size
        delta = (home / "expected.delta").stat().st_size
        print(f"PASS  exact summary, {size:,} baseline bytes and {delta:,} delta bytes, mode 0600")


if __name__ == "__main__":
    main()

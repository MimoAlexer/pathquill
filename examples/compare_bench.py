"""Compare two generated Linux trees directly and via two published snapshots plus diff."""

import argparse
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import tempfile
import time

from chain_bench import check_output, fields, line, seal
from watch_record_bench import payload


SIDES = ("left", "right")


def populate(tree, rows):
    right = tree.name == "right"
    tree.mkdir()
    for i in range(rows):
        # Same bytes under two different names count as an add and a removal
        # without --moves. The other changes exercise mode, size and content.
        name = f"module-{i:07d}.dat" if i else ("added" if right else "deleted")
        data = payload(i)
        if right and i % 100 == 2:
            data += b"v2\n"
        if right and i == 3:
            data = data.upper()
        mode = 0o600 if right and i == 1 else 0o644
        path = tree / name
        path.write_bytes(data)
        path.chmod(mode)
        yield line(dict(root="build", path=name, **dict(fields(data), mode=f"{mode:04o}")))

    pointer = tree / "pointer"
    if right:
        pointer.symlink_to("module-0000001.dat")
        info = dict(kind="symlink", mode="0777", target="module-0000001.dat")
    else:
        pointer.mkdir()
        pointer.chmod(0o755)
        info = dict(kind="dir", mode="0755")
    yield line(dict(root="build", path="pointer", **info))


def fixtures(home, rows):
    header = dict(schema="pathquill.snapshot.v1", roots=["build"], include=[], exclude=[],
                  entries=rows + 1)
    for side in SIDES:
        seal(home / f"{side}.pq", header, populate(home / side, rows))

    # Count changes from the recipe, independently of either saved inventory.
    longer = len(range(2, rows, 100))
    before = rows * len(payload(0))
    growth = 3 * longer
    summary = dict(schema="pathquill.summary.v1", root="build", changes=longer + 5,
                   added=1, removed=1, modified=longer + 2, replaced=1, moved=0,
                   files_before=rows, files_after=rows, bytes_before=before,
                   bytes_after=before + growth, bytes_delta=growth)
    return line(summary), summary["changes"]


def measure(binary, home, args, code, expected):
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen([binary, *args], cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=lambda: signal.alarm(120)) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        if child.returncode != code:
            err.seek(0)
            reason = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(f"{args[0]} expected exit {code}, got {child.returncode}. {reason}")
        out.seek(0)
        if out.read(len(expected) + 1) != expected:
            raise SystemExit(f"unexpected {args[0]} stdout")
    return elapsed, usage.ru_maxrss


def workflow(binary, home, direct, expected):
    if direct:
        args = ["compare", "--left", "build=left", "--right", "build=right", "--summary", "--check"]
        return measure(binary, home, args, 1, expected)

    # Every pair publishes two new private files. Time each process from
    # launch to exit, excluding Python validation and temporary cleanup.
    with tempfile.TemporaryDirectory(prefix="saved-", dir=home) as tmp:
        outputs = [Path(tmp) / f"{side}.pq" for side in SIDES]
        samples = []
        for side, path in zip(SIDES, outputs):
            args = ["snapshot", "--root", f"build={side}", "--output", path]
            samples.append(measure(binary, home, args, 0, b""))
        samples.append(measure(binary, home, ["diff", *outputs, "--summary", "--check"], 1, expected))
        for path in outputs:
            check_output(home / path.name, path)
        if set(Path(tmp).iterdir()) != set(outputs):
            raise SystemExit("unexpected files left beside the snapshots")
        wall, rss = zip(*samples)
        return sum(wall), max(rss)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=8000, help="regular files per tree (default 8000)")
    parser.add_argument("--rounds", type=int, default=4, help="timed pairs after warmup (default 4)")
    args = parser.parse_args()
    if not 4 <= args.rows <= 100000 or not 1 <= args.rounds <= 30:
        parser.error("use 4–100000 rows and 1–30 rounds")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-compare-") as tmp:
        home = Path(tmp).resolve()
        expected, changes = fixtures(home, args.rows)
        print(f"{args.rows:,} files per tree, {changes:,} changes, {args.rounds} timed pairs. "
              "Wall time includes CLI startup, capture and any snapshot publication.", flush=True)
        samples = {True: [], False: []}
        for pair in range(args.rounds + 1):
            for direct in ((True, False) if pair % 2 == 0 else (False, True)):
                result = workflow(binary, home, direct, expected)
                if pair:
                    samples[direct].append(result)
        for direct, data in samples.items():
            wall, rss = zip(*data)
            label = "compare" if direct else "2 snapshots + diff"
            print(f"{label:19} median {median(wall):9.2f} ms   peak child RSS {max(rss):,} KiB")
        print("PASS  both reports exact with exit 1 and both private snapshots verified")


if __name__ == "__main__":
    main()

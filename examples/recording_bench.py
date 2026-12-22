"""Benchmark offline recording commands under a 24-descriptor limit on Linux."""

import argparse
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time

from chain_bench import check_output, fields, line, seal


NOFILE = 24


def state(index, steps):
    files = dict(counter=fields(f"revision {index}\n".encode("ascii")),
                 settings=fields(b"trial" if 2 <= index < steps - 1 else b"default"),
                 stable=fields(b"unchanged"))
    if index % 2 and index < steps:
        files["scratch"] = fields(b"temporary")
    if index == steps:
        files["new"] = fields(b"release")
    return files


def snapshot(path, files):
    header = dict(schema="pathquill.snapshot.v1", roots=["build"], include=[], exclude=[],
                  entries=len(files))
    return seal(path, header, (line(dict(root="build", path=name, **files[name]))
                                for name in sorted(files)))


def delta(path, base, target, edits):
    header = dict(schema="pathquill.delta.v1", base=base, target=target, changes=len(edits))
    seal(path, header, map(line, edits))


def fixtures(home, steps):
    recording = home / "recording"
    recording.mkdir(mode=0o700)
    after = final = state(steps, steps)
    target = end = snapshot(home / "expected.pq", final)
    # Create files backwards. Only the scan numbers encode chronological order.
    for index in range(steps, 0, -1):
        before = state(index - 1, steps)
        base = snapshot(recording / "base.pq" if index == 1 else None, before)
        edits = []
        for name in sorted(before.keys() | after.keys()):
            if before.get(name) == after.get(name):
                continue
            edit = dict(root="build", path=name)
            if name in after:
                edit.update(op="put", **after[name])
            else:
                edit.update(op="drop")
            edits.append(edit)
        scan = 2 + 3 * index + 2 * (index // 7)
        delta(recording / f"step-{scan:020d}.delta", base, target, edits)
        after, target = before, base

    # Only two puts survive compaction, regardless of how many steps ran.
    delta(home / "expected.delta", base, end, [
        dict(root="build", path=name, op="put", **final[name]) for name in ("counter", "new")
    ])
    return line(dict(schema="pathquill.chain.v1", valid=True, deltas=steps,
                     entries=4, base=base, target=end))


def history(steps):
    # These ordinals count transitions. Missing scans do not create extra steps.
    def row(name, first, last, added, removed, modified, net, before, after):
        return line(dict(schema="pathquill.history.v1", root="build", path=name,
                         first_step=first, last_step=last, changes=added + removed + modified,
                         added=added, removed=removed, modified=modified, replaced=0,
                         net=net, before=before, after=after))

    cycles = steps // 2
    default = fields(b"default")
    detail = b"".join((
        row("counter", 1, steps, 0, 0, steps, "modified",
            fields(b"revision 0\n"), fields(f"revision {steps}\n".encode("ascii"))),
        row("new", steps, steps, 1, 0, 0, "added", None, fields(b"release")),
        row("scratch", 1, 2 * cycles, cycles, cycles, 0, "transient", None, None),
        row("settings", 2, steps - 1, 0, 0, 2, "restored", default, default),
    ))
    summary = line(dict(schema="pathquill.history-summary.v1", root="build",
                        snapshots=steps + 1, paths=4, changes=steps + 3 + 2 * cycles,
                        added=cycles + 1, removed=cycles, modified=steps + 2, replaced=0,
                        net_changes=2, restored=1, transient=1))
    return detail, summary


def measure(binary, home, command, options, expected):
    def limits():
        signal.alarm(120)
        resource.setrlimit(resource.RLIMIT_NOFILE, (NOFILE, NOFILE))

    args = [binary, command, "--recording", "recording", *options]
    label = "history summary" if "--summary" in options else command
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=err, preexec_fn=limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = 1000 * (time.perf_counter() - start)
        print(f"{label:16} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode:
            err.seek(0)
            raise SystemExit(err.read(4096).decode("utf-8", errors="replace") or f"{label} failed")
        out.seek(0)
        if out.read(len(expected) + 1) != expected:
            raise SystemExit(f"unexpected {label} stdout")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--steps", type=int, default=1200, help="recorded deltas (default 1200)")
    args = parser.parse_args()
    if not 4 <= args.steps <= 20000:
        parser.error("use 4–20000 steps")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recording-") as tmp:
        home = Path(tmp).resolve()
        receipt = fixtures(home, args.steps)
        detail, summary = history(args.steps)
        print(f"{args.steps:,} recorded deltas with scan gaps, child RLIMIT_NOFILE {NOFILE}")
        measure(binary, home, "verify", (), receipt)
        for command, suffix in (("replay", "pq"), ("squash", "delta")):
            result = home / f"output.{suffix}"
            measure(binary, home, command, ("--output", result), b"")
            check_output(home / f"expected.{suffix}", result)
        measure(binary, home, "history", (), detail)
        measure(binary, home, "history", ("--summary",), summary)
        print("PASS  exact receipt, private replay and two-put delta, history rows and totals")


if __name__ == "__main__":
    main()

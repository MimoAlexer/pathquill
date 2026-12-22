"""Compare full and windowed recording history through the same sealed prefix on Linux."""

import argparse
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import line, seal
from history_by_step_bench import measure as measure_steps
from saved_queries_bench import verify
from seal_bench import expected_seal
from stream_steps_bench import fixtures, location, metadata
from through_scan_bench import scan


PREFIX = ("--recording", "recording", "--through-scan", "21", "--expect-seal", "prefix.seal")
WINDOW = (*PREFIX, "--after-scan", "13")


def changed(rows):
    # Include the leading addition and the raw-byte final path exactly once.
    yield from range(0, rows + 3, 64)
    yield rows + 3


def recording(home, rows):
    base, steps, _, _ = fixtures(home, rows, save_expected=False)
    folder = home / "recording"
    folder.mkdir(mode=0o700)
    base.rename(folder / "base.pq")

    def path(i):
        return folder / f"step-{scan(i):020d}.delta"

    for i, delta in enumerate(steps, 1):
        delta.rename(path(i))

    # After three dense edits all keys exist. Rewrite a sparse subset,
    # keep one unchanged observation, then restore the preceding state.
    roots = ["alpha", "idle", "zulu"]
    header = dict(schema="pathquill.snapshot.v1", roots=roots, include=[], exclude=[], entries=rows + 4)

    def inventory(rewrite):
        for i in range(rows + 4):
            edit = rewrite and (i % 64 == 0 or i == rows + 3)
            yield line(dict(**location(rows, i), **metadata(4 if edit else 3, i)))

    original = seal(None, header, inventory(False))
    edited = seal(None, header, inventory(True))
    count = sum(1 for _ in changed(rows))
    for step, before, after, version in ((4, original, edited, 4), (5, edited, edited, None),
                                          (6, edited, original, 3), (7, original, edited, 4)):
        delta = dict(schema="pathquill.delta.v1", base=before, target=after,
                     changes=count if version else 0)
        edits = (line(dict(**location(rows, i), op="put", **metadata(version, i)))
                 for i in changed(rows)) if version else ()
        seal(path(step), delta, edits)
    # Scan 25 falls outside both queries. The seal still includes scans
    # 5, 8 and 11 even when the report starts after scan 13.
    (home / "prefix.seal").write_bytes(expected_seal(folder, 6))
    return path(1)


def details(rows, window):
    for i in changed(rows) if window else range(rows + 4):
        current = metadata(3, i)
        if window:
            first, last, adds, drops, edits = 1, 3, 0, 0, 2
            before, net = current, "restored"
        else:
            # Derive the first three transitions from adjacent inventories,
            # independently of the recorded patches. All survivors change.
            present = (1 <= i <= rows, i <= rows + 2 and i != rows // 2 + 1,
                       1 <= i <= rows + 1, True)
            pairs = list(zip(present, present[1:]))
            first = next(k for k, pair in enumerate(pairs, 1) if any(pair))
            sparse = i % 64 == 0 or i == rows + 3
            last = 6 if sparse else 3
            adds, drops = pairs.count((False, True)), pairs.count((True, False))
            edits = pairs.count((True, True)) + 2 * sparse
            before = metadata(0, i) if present[0] else None
            net = "modified" if before else "added"
        yield line(dict(schema="pathquill.history.v1", **location(rows, i),
                        first_step=first, last_step=last, changes=adds + drops + edits,
                        added=adds, removed=drops, modified=edits, replaced=0,
                        net=net, before=before, after=current))


def counts(rows):
    first = rows // 2 + 1
    return (("alpha", len(range(0, first, 64))), ("idle", 0),
            ("zulu", len(range(0, rows + 3, 64)) + 1 - len(range(0, first, 64))))


def by_step(rows):
    for step, (poll, delta) in enumerate(((14, 1), (17, 0), (20, -1)), 1):
        for label, paths in counts(rows):
            n = paths if delta else 0
            yield line(dict(schema="pathquill.history-step.v1", step=step, scan=poll,
                            root=label, changes=n, added=0, removed=0, modified=n,
                            replaced=0, files_delta=0, bytes_delta=delta * n))


def summaries(rows):
    for label, n in counts(rows):
        yield line(dict(schema="pathquill.history-summary.v1", root=label, snapshots=4,
                        paths=n, changes=2 * n, added=0, removed=0, modified=2 * n,
                        replaced=0, net_changes=0, restored=n, transient=0))


def measure(binary, home, args, label, options, expected, code=1):
    def limits():
        signal.alarm(300)
        if args.limit_mib:
            size = args.limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        output = Path(tmp) / "report.ndjson"
        command = [binary, "history", *options, "--stream-steps", "--check", "--output", output]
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
            if child.returncode != code or out.read(1) or (code == 1 and reason):
                raise SystemExit(f"{label} expected exit {code}, got {child.returncode} {reason!r}")
        if code == 2:
            if any(Path(tmp).iterdir()) or not reason:
                raise SystemExit("invalid prefix must fail with diagnostics and no output")
            return
        mode = output.lstat().st_mode
        if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600 or set(Path(tmp).iterdir()) != {output}:
            raise SystemExit("expected exactly one private regular report with mode 0600")
        with output.open("rb") as stream:
            size = verify(stream, expected)
        print(f"{label:13} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit 1   {size:,} bytes verified", flush=True)
        return size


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
    with tempfile.TemporaryDirectory(prefix="pq-history-window-") as tmp:
        home = Path(tmp).resolve()
        first = recording(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        restored = sum(n for _, n in counts(args.rows))
        print(f"{args.rows:,} base paths, six verified steps, three window steps, "
              f"child address space cap {cap}", flush=True)
        full = measure(binary, home, args, "full detail", PREFIX, details(args.rows, False))
        window = measure(binary, home, args, "window detail", WINDOW, details(args.rows, True))
        measure(binary, home, args, "window totals", (*WINDOW, "--summary"), summaries(args.rows))
        measure_steps(binary, home, args.limit_mib, "local steps", WINDOW,
                      b"".join(by_step(args.rows)), 1)
        measure_steps(binary, home, args.limit_mib, "empty window", (*PREFIX, "--after-scan", "21"),
                      b"", 0)

        # Alter only a skipped step's body. The seal still matches the
        # headers, but full chain verification must prevent publication.
        with first.open("ab") as stream:
            stream.write(b"{}\n")
        measure(binary, home, args, "bad prefix", WINDOW, (), code=2)
        print(f"PASS  {args.rows + 4:,} full paths, {restored:,} window restorations, "
              f"{full / window:.1f}x full/window byte ratio. Invalid prefix rejected.")


if __name__ == "__main__":
    main()

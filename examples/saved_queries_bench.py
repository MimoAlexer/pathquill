"""Measure saved inventory and link queries across many independent logical roots."""

import argparse
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import fields, line, seal


def layout(rows):
    active = max(6, (rows + 4999) // 5000)
    count, tail = divmod(rows, active)
    return [(f"build-{i:03d}", count + int(i < tail)) for i in range(active)] + [("idle", 0)]


def entries(roots):
    for number, (label, count) in enumerate(roots):
        blocks, tail = divmod(count, 5)
        for i in range(blocks):
            prefix = f"slot-{i:04d}"
            name = prefix + "-target"
            relay = prefix + "-forward"
            for suffix, target in (("a", name), ("b", relay), ("c", name + "/")):
                yield dict(root=label, path=prefix + "-audit-" + suffix,
                           kind="symlink", mode="0777", target=target)
            # These links and targets are outside the source selection.
            yield dict(root=label, path=relay, kind="symlink", mode="0777", target="./" + name)
            # The same name in another root can be a directory, a regular
            # file, or absent. A filler preserves the exact requested count.
            variant = (i + number) % 3
            if variant == 1:
                yield dict(root=label, path=name, kind="dir", mode="0755")
            else:
                path = name if variant == 0 else prefix + "-unused"
                yield dict(root=label, path=path, **fields(f"{label}/{path}".encode("ascii")))
        for i in range(tail):
            yield dict(root=label, path=f"tail-{i}", **fields(b"tail"))


def inspect_rows(roots):
    for entry in entries(roots):
        yield line(dict(schema="pathquill.entry.v1", **entry))


def link_rows(roots):
    for number, (label, count) in enumerate(roots):
        for i in range(count // 5):
            prefix = f"slot-{i:04d}"
            name = prefix + "-target"
            kind = ("file", "dir", None)[(i + number) % 3]
            for suffix, target, hops in (("a", name, 1), ("b", prefix + "-forward", 2),
                                         ("c", name + "/", 1)):
                status = "resolved"
                if kind is None:
                    status = "missing"
                elif suffix == "c" and kind == "file":
                    status = "not_directory"
                ok = status == "resolved"
                yield line(dict(schema="pathquill.link.v1", root=label,
                                path=prefix + "-audit-" + suffix, target=target,
                                status=status, hops=hops, resolved_path=name if ok else None,
                                resolved_kind=kind if ok else None))


def summary_rows(roots):
    for number, (label, count) in enumerate(roots):
        blocks = count // 5
        files = len(range(-number % 3, blocks, 3))
        missing = 3 * len(range((2 - number) % 3, blocks, 3))
        yield line(dict(schema="pathquill.links.v1", root=label, links=3 * blocks,
                        resolved=3 * blocks - missing - files, missing=missing,
                        unrecorded=0, absolute=0, escape=0, not_directory=files,
                        cycle=0, depth_limit=0))


def verify(stream, expected):
    for index, row in enumerate(expected, 1):
        if stream.read(len(row)) != row:
            raise SystemExit(f"unexpected query bytes at row {index:,}")
    if stream.read(1):
        raise SystemExit("unexpected trailing query bytes")
    return stream.tell()


def measure(binary, home, roots, limit_mib, query, summary=False, saved=True):
    args = [binary, query, "inventory"]
    if query == "links":
        args.extend(("--only", "*-audit-*", "--check"))
    if summary:
        args.append("--summary")
    code = 1 if query == "links" else 0
    expected = inspect_rows if query == "inspect" else summary_rows if summary else link_rows

    def limits():
        signal.alarm(300)
        if limit_mib:
            cap = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    # Keep one result at a time and exclude Python byte checks from timing.
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        output = Path(tmp) / "report.ndjson"
        if saved:
            args.extend(("--output", output))
        with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
            start = time.perf_counter()
            with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err, preexec_fn=limits) as child:
                _, status, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
            elapsed = (time.perf_counter() - start) * 1000
            out.seek(0)
            err.seek(0)
            reason = err.read(4096)
            if child.returncode != code or reason:
                raise SystemExit(f"{query} expected exit {code}, got {child.returncode} {reason!r}")
            if saved:
                mode = output.lstat().st_mode
                if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600 or out.read(1):
                    raise SystemExit("expected private mode 0600 output and empty stdout")
                with output.open("rb") as stream:
                    size = verify(stream, expected(roots))
            else:
                size = verify(out, expected(roots))
            if set(Path(tmp).iterdir()) != ({output} if saved else set()):
                raise SystemExit("unexpected files left beside the report")
    label = query + (" summary" if summary else " detail") + (" saved" if saved else " stdout")
    print(f"{label:22} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
          f"exit {code}   {size:,} bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=180000, help="inventory paths (default 180000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 30 <= args.rows <= 300000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 30–300000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    roots = layout(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-saved-queries-") as tmp:
        home = Path(tmp).resolve()
        header = dict(schema="pathquill.snapshot.v1", roots=[label for label, _ in roots],
                      include=[], exclude=[], entries=args.rows)
        seal(home / "inventory", header, map(line, entries(roots)))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        links = sum(3 * (count // 5) for _, count in roots)
        print(f"{args.rows:,} paths in {len(roots):,} roots including one empty root, "
              f"{links:,} selected links, child address space cap {cap}", flush=True)
        measure(binary, home, roots, args.limit_mib, "inspect")
        measure(binary, home, roots, args.limit_mib, "links")
        for saved in (True, False):
            measure(binary, home, roots, args.limit_mib, "links", summary=True, saved=saved)
        if set(home.iterdir()) != {home / "inventory"}:
            raise SystemExit("unexpected files left in the working directory")
        print("PASS  exact inventory, root-local link resolutions and both summary streams")


if __name__ == "__main__":
    main()

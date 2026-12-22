"""Query two points in a dense recording without saving any reconstructed inventory."""

import argparse
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time

from chain_bench import fields, line, seal
from saved_queries_bench import layout, verify
from seal_bench import expected_seal
from through_scan_bench import scan


def link(target):
    return dict(kind="symlink", mode="0777", target=target)


def records(roots, version, patch=False):
    for number, (label, count) in enumerate(roots):
        if not count:
            continue

        def emit(name, value):
            item = dict(root=label, path=name)
            if patch:
                item["op"] = "put" if value else "drop"
            if value:
                item.update(value)
            return line(item)

        # Every numbered key changes on every step. The unedited relay
        # still has to appear in the endpoint and follow its current target.
        regular = fields(b"x" * (32 + number + version))
        choices = (regular, link("relay"), link("target/"), link("./target"))
        role = (number + version) % 4
        for i in range(count - 2):
            yield emit(f"item-{i:06d}", choices[(i + role) % 4])
        if not patch:
            yield emit("relay", link("target"))

        # The same terminal name cycles through file, directory, absent
        # and FIFO across roots. A filler keeps each inventory the same size.
        if role == 2:
            if patch:
                yield emit("target", None)
            yield emit("unused", regular)
        else:
            kind = {0: regular, 1: dict(kind="dir", mode="0755"),
                    3: dict(kind="fifo", mode="0600")}
            yield emit("target", kind[role])
            if patch and role == 3:
                yield emit("unused", None)


def fixtures(home, roots):
    folder = home / "recording"
    folder.mkdir(mode=0o700)
    rows = sum(count for _, count in roots)
    header = dict(schema="pathquill.snapshot.v1", roots=[label for label, _ in roots],
                  include=[], exclude=[], entries=rows)
    previous = seal(folder / "base.pq", header, records(roots, 0))
    for version in range(1, 4):
        # Hash the generated target directly in memory one row at a time.
        target = seal(None, header, records(roots, version))
        changes = sum(n - 1 + int((i + version) % 4 in (2, 3))
                      for i, (_, n) in enumerate(roots) if n)
        step = dict(schema="pathquill.delta.v1", base=previous, target=target, changes=changes)
        seal(folder / f"step-{scan(version):020d}.delta", step, records(roots, version, patch=True))
        previous = target
    (home / "prefix.seal").write_bytes(expected_seal(folder, 2))


def expected(roots, version, query):
    # Count the four residue classes algebraically. The report oracle
    # consumes neither the serialized patches nor a replay of their edits.
    for i, (label, count) in enumerate(roots):
        role = (i + version) % 4
        numbered = max(0, count - 2)
        regular = len(range(-role % 4, numbered, 4))
        active = int(count > 0)
        links = numbered - regular + active
        if query == "inspect":
            files = regular + active * (role in (0, 2))
            yield line(dict(schema="pathquill.inventory.v1", root=label, entries=count,
                            files=files, dirs=active * (role == 1), symlinks=links,
                            fifos=active * (role == 3), sockets=0, blocks=0, chars=0,
                            bytes=files * (32 + i + version)))
        else:
            trailing = len(range((2 - role) % 4, numbered, 4))
            missing = links if role == 2 else 0
            not_dir = trailing if role in (0, 3) else 0
            yield line(dict(schema="pathquill.links.v1", root=label, links=links,
                            resolved=links - missing - not_dir, missing=missing, unrecorded=0,
                            absolute=0, escape=0, not_directory=not_dir, cycle=0, depth_limit=0))


def measure(binary, home, roots, limit_mib, query):
    def limits():
        signal.alarm(300)
        if limit_mib:
            cap = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    command = [binary, query, "--recording", "recording", "--stream-steps", "--summary"]
    version, code = 3, 0
    if query == "links":
        # The cutoff lies in the gap between scans 8 and 11.
        version, code = 2, 1
        command.extend(("--through-scan", str(scan(3) - 1), "--expect-seal", "prefix.seal", "--check"))
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=limits) as child:
            _, raw, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(raw)
        elapsed = (time.perf_counter() - start) * 1000
        err.seek(0)
        reason = err.read(4096)
        if child.returncode != code or reason:
            raise SystemExit(f"{query} expected exit {code}, got {child.returncode} {reason!r}")
        out.seek(0)
        size = verify(out, expected(roots, version, query))
    print(f"{query:7} at scan {scan(version):2}  {elapsed:9.2f} ms   peak RSS "
          f"{usage.ru_maxrss:,} KiB   exit {code}   {size:,} bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=100000, help="paths per state (default 100000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 30 <= args.rows <= 200000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 30–200000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    roots = layout(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-queries-") as tmp:
        home = Path(tmp).resolve()
        fixtures(home, roots)
        members = set((home / "recording").iterdir())
        size = sum(path.stat().st_size for path in members)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} paths, {len(roots)} roots, three dense deltas, "
              f"{size:,} recording bytes, child address space cap {cap}", flush=True)
        for query in ("inspect", "links"):
            measure(binary, home, roots, args.limit_mib, query)
            if set(home.iterdir()) != {home / "recording", home / "prefix.seal"} or \
                    set((home / "recording").iterdir()) != members:
                raise SystemExit("unexpected files left after query")
        print("PASS  exact latest inventory and earlier sealed link totals for every root")


if __name__ == "__main__":
    main()

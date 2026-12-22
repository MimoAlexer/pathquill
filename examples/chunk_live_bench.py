"""Measure bounded live checks and validate dense reports and hidden saved changes."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import fields, seal
from chunk_bench import PATTERN, count, groups, line, payload, permissions, populate, verify


VISIBLE = "group-000000/item-0000.dat"
INTERMEDIATE = fields(b"saved one-path edit")


def states(rows):
    # Generate the before/live pair from the fixture specification. Every
    # regular path changes, including every hard-link alias in each group.
    for group in groups(rows):
        data = payload(group)
        old = fields(b"before-" + data)
        live = dict(fields(data), mode=f"{permissions(group):04o}")
        for index in range(count(rows, group)):
            yield f"group-{group:06d}/item-{index:04d}.dat", old, live


def fixtures(home, rows):
    populate(home / "tree", rows)
    header = dict(schema="pathquill.snapshot.v1", roots=["data"], include=[PATTERN],
                  exclude=[], entries=rows)

    def snapshot(version):
        for name, old, live in states(rows):
            value = live if version == "live" else old
            if version == "step" and name == VISIBLE:
                value = INTERMEDIATE
            yield line(dict(root="data", path=name, **value))

    # Only one key changes in the saved step. The endpoint and final
    # inventory digests require no reconstructed snapshot files.
    base = seal(home / "base", header, snapshot("base"))
    endpoint = seal(None, header, snapshot("step"))
    target = seal(None, header, snapshot("live"))
    change = line(dict(root="data", path=VISIBLE, op="put", **INTERMEDIATE))
    seal(home / "step", dict(schema="pathquill.delta.v1", base=base, target=endpoint,
                             changes=1), [change])
    return endpoint, target


def report(rows, stepped):
    for name, old, live in states(rows):
        if stepped and name != VISIBLE:
            continue
        yield line(dict(schema="pathquill.change.v1", root="data", path=name,
                        event="modified", before=INTERMEDIATE if stepped else old, after=live))


def signature(blocks):
    digest = hashlib.sha256()
    size = 0
    for block in blocks:
        digest.update(block)
        size += len(block)
    return size, digest.digest()


def verify_delta(path, rows, endpoint, target):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("delta must be a private regular file with mode 0600")
    header = dict(schema="pathquill.delta.v1", base=endpoint, target=target, changes=rows)
    checksum = hashlib.sha256(line(header))
    with path.open("rb") as stream:
        actual = stream.readline(4096)
        for name, _, live in states(rows):
            expected = line(dict(root="data", path=name, op="put", **live))
            if stream.read(len(expected)) != expected:
                raise SystemExit(f"saved operation differs at {name}")
            checksum.update(expected)
        if stream.read(1):
            raise SystemExit("extra bytes in saved delta")
        if actual != line(dict(header, sha256=checksum.hexdigest())):
            raise SystemExit("wrong delta header, stepped base, live endpoint or checksum")
    return info.st_size


def measure(binary, home, output, args, stepped):
    flag = "--delta-output" if stepped else "--checkpoint"
    command = [binary, "check", "base", "--root", "data=tree", "--stats",
               "--chunk-entries", str(args.chunk_entries), flag, output]
    if stepped:
        command += ["--step", "step", "--only", VISIBLE]

    def limits():
        signal.alarm(600)
        if args.limit_mib:
            cap = args.limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    # Compute expectations before timing. Hash the child's stdout directly
    # from its pipe, so a dense report never occupies a Python list or file.
    expected = signature(report(args.rows, stepped))
    with tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=err, preexec_fn=limits) as child:
            actual = signature(iter(lambda: child.stdout.read(65536), b""))
            _, raw, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(raw)
        elapsed = time.perf_counter() - start
        err.seek(0)
        stats = err.read(4096)
    if child.returncode != 1:
        reason = stats.decode("utf-8", errors="replace").strip()
        raise SystemExit(f"{flag} expected exit 1, got {child.returncode}. {reason}")
    if actual != expected:
        raise SystemExit(f"{flag} report differs from expected {expected[0]:,} bytes")
    if len(stats) == 4096 or stats.count(b"\n") != 1 or not stats.endswith(b"\n"):
        raise SystemExit(f"{flag} expected one scan metric")
    row = json.loads(stats)
    hashed = sum(count(args.rows, g) * len(payload(g)) for g in groups(args.rows))
    counters = dict(schema="pathquill.scan.v1", scan=1, roots=1, entries=args.rows,
                    files=args.rows, hashed_files=args.rows, bytes_hashed=hashed, cache_hits=0)
    if any(row.get(k) != v for k, v in counters.items()):
        raise SystemExit(f"{flag} unexpected live scan counts {row}")
    print(f"{flag:14} {elapsed * 1000:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
          f"exit 1   {actual[0]:,} report bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=100000, help="changed paths (default 100000)")
    parser.add_argument("--chunk-entries", type=int, default=2048, help="batch size (default 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 rows and 1–1000000 chunk entries")
    if not 0 <= args.limit_mib <= 32768:
        parser.error("use 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-chunk-live-") as tmp:
        home = Path(tmp).resolve()
        endpoint, target = fixtures(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} live edits, batches of {args.chunk_entries:,}, child AS cap {cap}. "
              "Timing includes stdout consumption, excludes fixtures and saved-file validation.",
              flush=True)
        for stepped in (False, True):
            with tempfile.TemporaryDirectory(prefix="result-", dir=home) as folder:
                output = Path(folder) / "saved"
                measure(binary, home, output, args, stepped)
                if any(item != output for item in output.parent.iterdir()):
                    raise SystemExit("unexpected file left in output directory")
                if stepped:
                    size = verify_delta(output, args.rows, endpoint, target)
                    print(f"PASS  one visible change, {args.rows - 1:,} hidden changes, "
                          f"{size:,} verified delta bytes relative to the saved step")
                else:
                    size = verify(output, args.rows)
                    print(f"PASS  {args.rows:,} visible changes, {size:,} verified checkpoint bytes")


if __name__ == "__main__":
    main()

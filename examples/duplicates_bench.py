"""Benchmark offline duplicate reporting with sparse matches in two synthetic roots."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time


BLOCK = 262144
ROOTS = ("alpha", "zulu")


def line(record):
    return json.dumps(record, separators=(",", ":")).encode("ascii") + b"\n"


def groups(rows):
    # Positions are zero-based. Every path is eligible, including the one-byte group.
    result = [(0, 7, rows - 1), (2, 5)]
    if rows <= BLOCK:
        result.append((rows - 4, rows - 3))
    for boundary in range(BLOCK, rows, BLOCK):
        remaining = rows - boundary
        if remaining < 4:
            # The last path already belongs to the cross-root group.
            if remaining > 1:
                result[0] += (boundary,)
            continue
        result.extend([(boundary - 1, boundary), (boundary + 1, boundary + 2)])
        if remaining >= 6:
            result.append((boundary - 4, boundary + 3))
    return result


def location(index, rows):
    if index == rows - 1:
        return dict(root=ROOTS[1], path=None, path_hex="ff")
    split = rows // 2
    which = int(index >= split)
    return dict(root=ROOTS[which], path=f"item-{index - which * split:09d}")


def generate(path, rows):
    # Hashing one additional byte per row gives distinct, reproducible file
    # signatures. Only metadata is written. Known copies reuse an earlier signature.
    planned = groups(rows)
    copies = {}
    expected = {}
    total = rows * (rows + 1) // 2
    extra_bytes = 0
    for members in planned:
        size = members[0] + 1
        digest = hashlib.sha256(b"x" * size).hexdigest()
        extra_bytes += size * (len(members) - 1)
        for i in members:
            if i in expected or not 0 <= i < rows:
                raise ValueError("overlapping or out-of-range fixture groups")
            expected[i] = line(dict(schema="pathquill.duplicate.v1", **location(i, rows),
                                    size=size, sha256=digest, copies=len(members)))
            if i != members[0]:
                copies[i] = (size, digest)
                total += size - (i + 1)

    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[], entries=rows)
    checksum = hashlib.sha256(line(header))
    content = hashlib.sha256()
    with path.open("xb") as out:
        out.write(line(dict(header, sha256="0" * 64)))
        for i in range(rows):
            content.update(b"x")
            if i in copies:
                size, digest = copies[i]
            else:
                size, digest = i + 1, content.hexdigest()
            row = line(dict(**location(i, rows), kind="file", mode="0600" if i % 2 else "0644",
                            size=size, sha256=digest))
            checksum.update(row)
            out.write(row)
        out.seek(0)
        out.write(line(dict(header, sha256=checksum.hexdigest())))

    details = b"".join(expected[i] for i in sorted(expected))
    summary = dict(schema="pathquill.duplicates.v1", files=rows, bytes=total, groups=len(planned),
                   duplicate_paths=len(expected), extra_paths=len(copies), extra_bytes=extra_bytes)
    return details, line(summary)


def run(binary, snapshot, limit_mib, flags, expected, status):
    def limits():
        signal.alarm(240)
        if limit_mib:
            n = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (n, n))

    command = ["duplicates", *flags]
    label = " ".join(command)
    home = snapshot.parent
    # wait4 isolates each native child's peak RSS. Bound reads even on bad output.
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen([binary, *command, snapshot], cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=limits) as child:
            _, raw, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(raw)
        elapsed = (time.perf_counter() - start) * 1000
        print(f"{label:30} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode != status:
            err.seek(0)
            message = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(f"{label} expected status {status}, got {child.returncode} {message}")
        out.seek(0)
        if out.read(len(expected) + 1) != expected:
            raise SystemExit(f"{label} returned unexpected NDJSON")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=300000, help="eligible files (default 300000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables the cap)")
    args = parser.parse_args()
    if not 16 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 16–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-duplicates-") as tmp:
        snapshot = Path(tmp).resolve() / "inventory"
        details, summary = generate(snapshot, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "disabled"
        print(f"{args.rows:,} files, {snapshot.stat().st_size:,} inventory bytes, "
              f"child address space cap {cap}", flush=True)
        run(binary, snapshot, args.limit_mib, [], details, 0)
        run(binary, snapshot, args.limit_mib, ["--summary", "--check"], summary, 1)
        totals = json.loads(summary)
        print(f"PASS  {totals['groups']} groups, {totals['duplicate_paths']} duplicate paths, "
              f"{totals['extra_paths']} extra paths, {totals['extra_bytes']:,} extra bytes")


if __name__ == "__main__":
    main()

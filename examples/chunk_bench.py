"""Compare ordinary and bounded-memory snapshots on a generated Linux directory tree."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import select
import signal
import stat
import subprocess
import tempfile
import time


GROUP = 1000
PATTERN = "**/*.dat"


def line(row):
    return json.dumps(row, separators=(",", ":")).encode("ascii") + b"\n"


def groups(rows):
    return range((rows + GROUP - 1) // GROUP)


def count(rows, group):
    return min(GROUP, rows - group * GROUP)


def payload(group):
    return f"artifact-{group:06d}\n".encode("ascii") + b"x" * (group % 37)


def permissions(group):
    return 0o640 if group % 2 else 0o600


def populate(tree, rows):
    # Reverse creation order deliberately. Each group has its own regular
    # file and at most 999 aliases. There are exactly rows regular paths.
    tree.mkdir(mode=0o700)
    for group in reversed(groups(rows)):
        folder = tree / f"group-{group:06d}"
        folder.mkdir(mode=0o700)
        last = count(rows, group) - 1
        source = folder / f"item-{last:04d}.dat"
        with source.open("xb") as out:
            out.write(payload(group))
        source.chmod(permissions(group))
        for index in reversed(range(last)):
            os.link(source, folder / f"item-{index:04d}.dat", follow_symlinks=False)


def verify(path, rows):
    # The expected sequence comes from the fixture specification alone.
    # Neither a live rewalk nor the CLI's own snapshot reader is the oracle.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit(f"{path.name} must be a private regular file with mode 0600")
    header = dict(schema="pathquill.snapshot.v1", roots=["data"], include=[PATTERN],
                  exclude=[], entries=rows)
    digest = hashlib.sha256(line(header))
    body_bytes = 0
    seen = 0
    with path.open("rb") as manifest:
        actual_header = manifest.readline(4096)
        for group in groups(rows):
            data = payload(group)
            metadata = dict(kind="file", mode=f"{permissions(group):04o}", size=len(data),
                            sha256=hashlib.sha256(data).hexdigest())
            for index in range(count(rows, group)):
                name = f"group-{group:06d}/item-{index:04d}.dat"
                expected = line(dict(root="data", path=name, **metadata))
                if manifest.read(len(expected)) != expected:
                    raise SystemExit(f"{path.name} differs at row {seen + 1:,}, expected {name}")
                digest.update(expected)
                body_bytes += len(expected)
                seen += 1
        if seen != rows or manifest.read(1):
            raise SystemExit(f"{path.name} has an unexpected row count or trailing bytes")
    expected_header = line(dict(header, sha256=digest.hexdigest()))
    if actual_header != expected_header:
        raise SystemExit(f"{path.name} header or SHA-256 does not match the generated tree")
    if info.st_size != len(expected_header) + body_bytes:
        raise SystemExit(f"{path.name} size does not match the expected serialized byte count")
    return info.st_size


def measure(binary, home, output, mode, config):
    command = [binary, "snapshot", "--root", "data=tree", "--include", PATTERN]
    limit = 0
    if mode == "chunked":
        command += ["--chunk-entries", str(config.chunk_entries)]
        limit = config.limit_mib
    command += ["--output", output]

    def limits():
        signal.alarm(600)
        if limit:
            size = limit * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    # Read both pipes incrementally, including unexpected output. wait4
    # provides a separate peak RSS (KiB on Linux) for each invocation.
    stdout_bytes = 0
    diagnostic = bytearray()
    start = time.perf_counter()
    with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, preexec_fn=limits) as child:
        pipes = [child.stdout, child.stderr]
        while pipes:
            for pipe in select.select(pipes, [], [])[0]:
                block = os.read(pipe.fileno(), 65536)
                if not block:
                    pipes.remove(pipe)
                elif pipe is child.stdout:
                    stdout_bytes += len(block)
                else:
                    diagnostic.extend(block[:4096 - len(diagnostic)])
        _, raw, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(raw)
    seconds = time.perf_counter() - start
    if child.returncode or stdout_bytes:
        reason = diagnostic.decode("utf-8", errors="replace").strip()
        raise SystemExit(f"{mode} exit {child.returncode}, stdout {stdout_bytes:,} bytes. {reason}")

    size = verify(output, config.rows)
    if any(item != output for item in output.parent.iterdir()):
        raise SystemExit(f"{mode} left unexpected files in its private destination directory")
    cap = f"{limit} MiB" if limit else "off"
    print(f"{mode:8}  {seconds * 1000:10.2f} ms   {config.rows / seconds:12,.0f} paths/s   "
          f"peak RSS {usage.ru_maxrss:9,} KiB   AS cap {cap}   {size:,} bytes verified",
          flush=True)
    return seconds, usage.ru_maxrss, size


def compare(a, b):
    with a.open("rb") as ordinary, b.open("rb") as chunked:
        offset = 0
        while True:
            block = ordinary.read(65536)
            if chunked.read(65536) != block:
                raise SystemExit(f"outputs differ in the block starting at byte {offset:,}")
            if not block:
                return
            offset += len(block)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=150000,
                        help="regular paths in groups of up to 1000 (default 150000)")
    parser.add_argument("--chunk-entries", type=int, default=2048,
                        help="entry limit passed to chunked capture (default 2048)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="chunked child address space in MiB (default 48, 0 disables)")
    parser.add_argument("--mode", choices=("ordinary", "chunked", "both"), default="both")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 rows and 1–1000000 chunk entries")
    if not 0 <= args.limit_mib <= 32768:
        parser.error("use 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    modes = ("ordinary", "chunked") if args.mode == "both" else (args.mode,)
    with tempfile.TemporaryDirectory(prefix="pq-chunk-") as temp:
        home = Path(temp).resolve()
        populate(home / "tree", args.rows)
        print(f"{args.rows:,} generated regular paths, {len(groups(args.rows)):,} file inodes, "
              f"chunk size {args.chunk_entries:,}. Timing excludes setup and validation.",
              flush=True)
        results = {}
        targets = {}
        for mode in modes:
            folder = home / mode
            folder.mkdir(mode=0o700)
            targets[mode] = folder / f"{mode}.ndjson"
            results[mode] = measure(binary, home, targets[mode], mode, args)
        if args.mode == "both":
            t0, rss0, bytes0 = results["ordinary"]
            t1, rss1, bytes1 = results["chunked"]
            if bytes0 != bytes1:
                raise SystemExit("ordinary and chunked output sizes differ")
            compare(targets["ordinary"], targets["chunked"])
            print(f"PASS  {bytes1:,} identical bytes. Chunked minus ordinary peak RSS "
                  f"{rss1 - rss0:+,} KiB. Chunked throughput {t0 / t1:.3f}x ordinary.")
        else:
            print(f"PASS  {args.rows:,} rows and the sealed header match the independent oracle.")


if __name__ == "__main__":
    main()

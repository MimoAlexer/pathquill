"""Measure dense atomic diff and delta output against an independent streaming oracle."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import selectors
import signal
import stat
import subprocess
import tempfile
import time


def line(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def location(i, rows):
    # Overlap relative names across labels, retain an empty middle root, and
    # finish with a raw byte name that sorts after every ordinary name.
    split = (rows + 1) // 2
    root = "alpha" if i < split else "zulu"
    if i == rows - 1:
        return dict(root=root, path=None, path_hex="ff")
    j = i if i < split else i - split
    suffix = '\n"\\' if j % 4093 == 0 else ""
    return dict(root=root, path=f"item-{j:09d}{suffix}")


def metadata(i, changed):
    # Every digest changes. Some files also grow or change permissions.
    data = (b"new-" if changed else b"old-") + b"%09d" % i
    if changed and i % 3 == 1:
        data += b"!"
    mode = "0600" if changed and i % 7 == 0 else "0644"
    return dict(kind="file", mode=mode, size=len(data), sha256=hashlib.sha256(data).hexdigest())


def inventory(path, rows, changed):
    header = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                  include=[], exclude=[], entries=rows)
    digest = hashlib.sha256(line(header))
    with path.open("xb") as out:
        out.write(line(dict(header, sha256="0" * 64)))
        for i in range(rows):
            record = line(dict(**location(i, rows), **metadata(i, changed)))
            digest.update(record)
            out.write(record)
        out.seek(0)
        out.write(line(dict(header, sha256=digest.hexdigest())))
    return digest.hexdigest()


def run(binary, home, output, mode, limit_mib):
    def limits():
        signal.alarm(240)
        if limit_mib:
            size = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    args = [binary, mode, "before", "after", "--output", output]
    expected_status = 1 if mode == "diff" else 0
    if mode == "diff":
        args.append("--check")

    # Drain both streams so even an erroneous full stdout stream cannot fill
    # a pipe, consume unbounded memory, or leave a second result on disk.
    diagnostic = bytearray()
    stdout_bytes = 0
    start = time.perf_counter()
    with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, preexec_fn=limits) as child:
        with selectors.DefaultSelector() as streams:
            streams.register(child.stdout, selectors.EVENT_READ)
            streams.register(child.stderr, selectors.EVENT_READ)
            while streams.get_map():
                for key, _ in streams.select():
                    data = os.read(key.fd, 65536)
                    if not data:
                        streams.unregister(key.fd)
                    elif key.fileobj is child.stdout:
                        stdout_bytes += len(data)
                    else:
                        diagnostic.extend(data[:4096 - len(diagnostic)])
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
    ms = (time.perf_counter() - start) * 1000
    print(f"{mode:5}  {ms:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
          f"exit {child.returncode}   stdout {stdout_bytes:,} bytes", flush=True)
    if child.returncode != expected_status or stdout_bytes:
        message = diagnostic.decode("utf-8", errors="replace").strip()
        raise SystemExit(f"{mode} expected exit {expected_status} and empty stdout. {message}")


def verify(path, mode, rows, base, target):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit(f"{mode} output must be a private regular file with mode 0600")
    if list(path.parent.glob(".pathquill-*.tmp")):
        raise SystemExit(f"{mode} left staging files behind")

    with path.open("rb") as stream:
        if mode == "delta":
            # Save only the actual header. Compute its expected seal from
            # independently generated canonical operations as we go.
            actual_header = stream.readline(4096)
            prefix = dict(schema="pathquill.delta.v1", base=base, target=target, changes=rows)
            checksum = hashlib.sha256(line(prefix))
        for i in range(rows):
            key = location(i, rows)
            after = metadata(i, True)
            if mode == "diff":
                expected = line(dict(schema="pathquill.change.v1", **key, event="modified",
                                     before=metadata(i, False), after=after))
            else:
                expected = line(dict(**key, op="put", **after))
                checksum.update(expected)
            if stream.read(len(expected)) != expected:
                raise SystemExit(f"{mode} canonical bytes differ at body record {i + 1:,}")
        if stream.read(1):
            raise SystemExit(f"{mode} contains unexpected trailing bytes")
        if mode == "delta" and actual_header != line(dict(prefix, sha256=checksum.hexdigest())):
            raise SystemExit("delta header, endpoint digests or canonical checksum differ")
    print(f"PASS   {rows:,} {mode} records, all {info.st_size:,} bytes match", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=200000, help="changed files (default 200000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables the cap)")
    parser.add_argument("--mode", choices=("diff", "delta", "both"), default="both",
                        help="run either command independently or both (default)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    modes = ("diff", "delta") if args.mode == "both" else (args.mode,)
    with tempfile.TemporaryDirectory(prefix="pq-dense-") as tmp:
        home = Path(tmp).resolve()
        before, after = home / "before", home / "after"
        base = inventory(before, args.rows, False)
        target = inventory(after, args.rows, True)
        total = before.stat().st_size + after.stat().st_size
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "disabled"
        print(f"{args.rows:,} rows changed in full, {total:,} input bytes, "
              f"child address space cap {cap}", flush=True)
        for mode in modes:
            # Remove each large result before running the next command.
            with tempfile.TemporaryDirectory(prefix=mode + "-", dir=home) as folder:
                output = Path(folder) / "result.ndjson"
                run(binary, home, output, mode, args.limit_mib)
                verify(output, mode, args.rows, base, target)


if __name__ == "__main__":
    main()

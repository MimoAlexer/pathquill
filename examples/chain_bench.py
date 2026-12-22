"""Benchmark offline chain verification, replay and compaction using synthetic inventory records."""

import argparse
from contextlib import nullcontext
from functools import lru_cache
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


def line(record):
    return json.dumps(record, separators=(",", ":")).encode("ascii") + b"\n"


def seal(path, header, records):
    """Hash canonical lines once. Only the base and final inventories need files."""
    digest = hashlib.sha256(line(header))
    count = 0
    with path.open("xb") if path else nullcontext() as out:
        if out:
            out.write(line(dict(header, sha256="0" * 64)))
        for row in records:
            digest.update(row)
            count += 1
            if out:
                out.write(row)
        if count != header.get("entries", header.get("changes")):
            raise ValueError("fixture row count mismatch")
        if out:
            out.seek(0)
            out.write(line(dict(header, sha256=digest.hexdigest())))
    return digest.hexdigest()


def fields(data):
    return dict(kind="file", mode="0644", size=len(data), sha256=hashlib.sha256(data).hexdigest())


@lru_cache(maxsize=16)
def suffix(data):
    # The fixed set of file contents shares a handful of encoded metadata strings.
    return line(fields(data))[1:]


def fixtures(home, rows):
    end = 2 * rows
    middle = 2 * (rows // 2) + 1
    base, final = home / "base", home / "expected"
    # Only even keys below end initially exist. Each map overrides that initial state.
    states = [
        ({}, rows, base),
        ({0: b"edit", middle: b"temporary"}, rows + 1, None),
        ({0: None, end: b"append"}, rows, None),
        ({0: b"returned", end: b"tail edit", end + 1: b"last"}, rows + 2, final),
    ]

    def value(state, key):
        return state.get(key, b"A" if key < end and key % 2 == 0 else None)

    def records(state):
        for key in range(end + 2):
            data = value(state, key)
            if data is not None:
                yield b'{"root":"data","path":"entry-%09d",' % key + suffix(data)

    digests = []
    for state, count, path in states:
        header = dict(schema="pathquill.snapshot.v1", roots=["data"], include=[], exclude=[],
                      entries=count)
        digests.append(seal(path, header, records(state)))

    deltas = []
    for index, ((before, _, _), (after, _, _)) in enumerate(zip(states, states[1:])):
        edits = []
        for key in sorted(before.keys() | after.keys()):
            data = value(after, key)
            if value(before, key) == data:
                continue
            edit = dict(root="data", path=f"entry-{key:09d}")
            if data is None:
                edit.update(op="drop")
            else:
                edit.update(op="put", **fields(data))
            edits.append(line(edit))
        path = home / f"step-{index + 1}"
        header = dict(schema="pathquill.delta.v1", base=digests[index],
                      target=digests[index + 1], changes=len(edits))
        seal(path, header, edits)
        deltas.append(path)
    receipt = dict(schema="pathquill.chain.v1", valid=True, deltas=len(deltas),
                   entries=rows + 2, base=digests[0], target=digests[-1])
    return base, deltas, final, receipt


def run(binary, home, limit_mib, command, *args):
    def child_limits():
        signal.alarm(240)
        if limit_mib:
            size = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    # wait4 reports this child's peak RSS in KiB on Linux. Files avoid pipe backpressure.
    with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
        start = time.perf_counter()
        with subprocess.Popen([binary, command, *args], cwd=home, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, preexec_fn=child_limits) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = (time.perf_counter() - start) * 1000
        print(f"{command:8} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {child.returncode}", flush=True)
        if child.returncode:
            err.seek(0)
            reason = err.read(4096).decode("utf-8", errors="replace").strip()
            raise SystemExit(reason or f"{command} failed with status {child.returncode}")
        out.seek(0)
        if os.fstat(out.fileno()).st_size > 4096:
            raise SystemExit(f"unexpectedly large stdout from {command}")
        return out.read()


def check_output(expected, actual):
    mode = actual.lstat().st_mode
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
        raise SystemExit("output must be a private regular file with mode 0600")
    with expected.open("rb") as left, actual.open("rb") as right:
        offset = 0
        while True:
            chunk = left.read(65536)
            if chunk != right.read(65536):
                raise SystemExit(f"artifact mismatch in block at byte {offset}")
            if not chunk:
                return
            offset += len(chunk)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=200000, help="base entries (default 200000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables the cap)")
    parser.add_argument("--replay-only", action="store_true",
                        help="skip verification and compaction for comparison with v1.15")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)

    with tempfile.TemporaryDirectory(prefix="pq-chain-") as tmp:
        home = Path(tmp).resolve()
        base, deltas, expected, receipt = fixtures(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "disabled"
        print(f"{args.rows:,} base entries, {len(deltas)} deltas, {receipt['entries']:,} final "
              f"entries, child address space cap {cap}", flush=True)
        if not args.replay_only:
            data = run(binary, home, args.limit_mib, "verify", base, *deltas)
            if data.count(b"\n") != 1 or not data.endswith(b"\n"):
                raise SystemExit("expected one LF-terminated chain receipt")
            result = json.loads(data)
            if result != receipt or result["valid"] is not True:
                raise SystemExit(f"unexpected chain receipt {result!r}")
        actual = home / "replayed"
        if run(binary, home, args.limit_mib, "replay", base, *deltas, "--output", actual):
            raise SystemExit("replay --output wrote to stdout")
        check_output(expected, actual)
        print(f"PASS  private replay matches all {expected.stat().st_size:,} expected bytes")
        if not args.replay_only:
            compact, direct = home / "compact", home / "direct"
            if run(binary, home, args.limit_mib, "squash", base, *deltas, "--output", compact):
                raise SystemExit("squash --output wrote to stdout")
            if run(binary, home, args.limit_mib, "delta", base, expected, "--output", direct):
                raise SystemExit("delta --output wrote to stdout")
            check_output(direct, compact)
            with compact.open("rb") as stream:
                if json.loads(stream.readline())["changes"] != 3:
                    raise SystemExit("expected exactly three net operations")
            chain_bytes = sum(p.stat().st_size for p in deltas)
            print(f"PASS  8 operations in {chain_bytes:,} bytes reduced to the exact "
                  f"3-operation endpoint delta of {compact.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()

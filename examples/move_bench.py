"""Measure sparse move reports on two independently sealed inventories."""

import argparse
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import tempfile
import time


def encoded(record):
    return json.dumps(record, separators=(",", ":")).encode() + b"\n"


def generate(path, count, moved):
    header = dict(schema="pathquill.snapshot.v1", roots=["build"], include=[], exclude=[],
                  entries=count)
    checksum = hashlib.sha256(encoded(header))
    with path.open("xb") as out:
        out.write(encoded(dict(header, sha256="0" * 64)))
        for index in range(count):
            basename = b"moved" if moved and index == count - 1 else b"entry"
            digest = hashlib.sha256(index.to_bytes(8, "little")).hexdigest().encode()
            row = (b'{"root":"build","path":"%s-%09d","kind":"file","mode":"0640",'
                   b'"size":8,"sha256":"%s"}\n' % (basename, index, digest))
            checksum.update(row)
            out.write(row)
        out.seek(0)
        out.write(encoded(dict(header, sha256=checksum.hexdigest())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=200000)
    parser.add_argument("--limit-mib", type=int, default=48)
    config = parser.parse_args()
    if not 1 <= config.rows <= 1000000 or not 0 <= config.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB, with 0 for no extra limit")
    cli = config.binary.resolve(strict=True)
    output_hash = hashlib.sha256()

    def cap():
        size = config.limit_mib * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (size, size))

    with tempfile.TemporaryDirectory(prefix="pq-large-moves-") as folder:
        a, b = Path(folder) / "a", Path(folder) / "b"
        generate(a, config.rows, False)
        generate(b, config.rows, True)
        print(f"{config.rows:,} unique files each, {a.stat().st_size + b.stat().st_size:,} bytes")
        if config.limit_mib:
            print(f"Child virtual address space capped at {config.limit_mib} MiB.")

        def run(*flags):
            start = time.perf_counter()
            p = subprocess.run([cli, "diff", "--moves", "--check", *flags, a, b],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                               preexec_fn=cap if config.limit_mib else None)
            total_ms = (time.perf_counter() - start) * 1000
            print(f"diff --moves {' '.join(flags):18} {total_ms:9.2f} ms   exit {p.returncode}")
            if p.returncode != 1 or p.stderr:
                raise SystemExit(p.stderr.decode(errors="replace") or "unexpected status")
            output_hash.update(p.stdout)
            return json.loads(p.stdout)

        pair = run()
        totals = run("--summary")
        edge = run("--only", "moved-*")
        suffix = f"-{config.rows - 1:09}"
        if not (pair["event"] == "moved" and pair["from_path"] == "entry" + suffix
                and pair["path"] == "moved" + suffix and pair["before"] == pair["after"]
                and totals["moved"] == totals["changes"] == 1
                and totals["files_before"] == totals["files_after"] == config.rows
                and totals["bytes_before"] == totals["bytes_after"] == config.rows * 8
                and edge["event"] == "added" and edge["path"] == pair["path"]):
            raise SystemExit("unexpected move or boundary event")
        print(f"Peak child RSS across commands {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss:,} KiB")
        print("Output SHA-256", output_hash.hexdigest())
        print("PASS: unique pair, summary and selected boundary")


if __name__ == "__main__":
    main()

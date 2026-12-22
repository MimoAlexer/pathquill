"""Bound a resumed watch against a large generated deletion backlog."""

import argparse
from pathlib import Path
import resource
import subprocess
import tempfile
import time

from chain_bench import check_output, line, seal, suffix


def fixtures(home, rows):
    (home / "empty").mkdir()
    header = dict(schema="pathquill.snapshot.v1", roots=["data"], include=[], exclude=[])
    payload = suffix(b"old")
    records = (b'{"root":"data","path":"entry-%09d",' % i + payload for i in range(rows))
    seal(home / "base", dict(header, entries=rows), records)
    seal(home / "expected", dict(header, entries=0), ())
    return line(dict(schema="pathquill.summary.v1", scan=1, root="data", changes=1,
                     added=0, removed=1, modified=0, replaced=0, moved=0,
                     files_before=1, files_after=0, bytes_before=3, bytes_after=0, bytes_delta=-3))


def exercise(binary, home, args, expected, kind, limit):
    def limits():
        if args.limit_mib:
            maximum = args.limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (maximum, maximum))

    option = "--limit-" + kind
    refused = limit < args.rows
    publish = not refused and kind == "settled"
    output = home / f"{kind}-{limit}.pq"
    command = [binary, "watch", "--root", "data=empty", "--from", "base",
               "--scans", "1", "--debounce-ms", "60000" if kind == "pending" else "0",
               "--summary", "--only=entry-000000000", "--check", option, str(limit)]
    if refused or publish:
        command += ["--checkpoint", output]
    start = time.perf_counter()
    with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, preexec_fn=limits) as child:
        # communicate() has a finite timeout and drains both pipes.
        try:
            data, err = child.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
    elapsed = (time.perf_counter() - start) * 1000
    status = 2 if refused else int(publish)
    if child.returncode != status or data != (expected if publish else b""):
        raise SystemExit(f"{option} {limit}: exit {child.returncode}, {data[:300]!r}, {err[:300]!r}")
    if not err.startswith(b"pathquill: ready\n") or (option.encode() in err) != refused:
        raise SystemExit(f"unexpected diagnostic {err[:300]!r}")
    if publish:
        check_output(home / "expected", output)
    elif output.exists():
        raise SystemExit("a rejected or pending observation published a checkpoint")
    print(f"{kind:8} limit {limit:7,}  {elapsed:9.2f} ms   exit {status}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=30000)
    parser.add_argument("--limit-mib", type=int, default=64, help="child virtual memory limit, 0 disables")
    args = parser.parse_args()
    if not 2 <= args.rows <= 500000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 2–500000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-capacity-") as tmp:
        home = Path(tmp).resolve()
        expected = fixtures(home, args.rows)
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} removed files, one visible, child address space cap {cap}")
        for kind in ("pending", "settled"):
            for limit in (min(args.rows // 2, 100), args.rows - 1, args.rows):
                exercise(binary, home, args, expected, kind, limit)
        print("PASS  complete refusal, exact pending threshold and verified empty checkpoint")


if __name__ == "__main__":
    main()

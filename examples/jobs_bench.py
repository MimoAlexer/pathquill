"""Compare native worker counts with byte-identical output as a prerequisite."""

import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time

CLI = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
SIZES = (1, 2, 4)
ROUNDS = 5


with tempfile.TemporaryDirectory(prefix="pq-jobs-") as tmp:
    tree = Path(tmp)
    for i in range(32):
        (tree / f"item-{i:02}").write_bytes(bytes([i]) * 2**21)

    def capture(workers):
        start = time.perf_counter_ns()
        result = subprocess.run(
            [CLI, "snapshot", "--root", f"set={tree}", "--jobs", str(workers), "--stats"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=60, check=True)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        stats = json.loads(result.stderr)
        if (stats["files"], stats["bytes_hashed"], stats["cache_hits"]) != (32, 2**26, 0):
            raise SystemExit("incorrect hash workload")
        return result.stdout, elapsed, stats["elapsed_us"] / 1000

    expected = capture(1)[0]
    times = {n: [] for n in SIZES}
    for i in range(ROUNDS):
        for j in range(len(SIZES)):
            n = SIZES[(j + i) % len(SIZES)]
            manifest, wall_ms, scan_ms = capture(n)
            if manifest != expected:
                raise SystemExit(f"unexpected output from {n} workers")
            times[n].append((wall_ms, scan_ms))
    print(f"32 files × 2 MiB. {ROUNDS} measured processes per worker count in rotating order.")
    for n in SIZES:
        wall, scan = zip(*times[n])
        print(f"{n} worker(s): median {median(wall):8.2f} ms wall, {median(scan):8.2f} ms scan")
    print("All manifests match byte for byte.")

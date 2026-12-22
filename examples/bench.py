"""Time complete CLI invocations over generated fixtures with warm caches."""

from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time

cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
runs = 7


def call(*args):
    return subprocess.run([cli, *args], check=True, capture_output=True, timeout=60).stdout


def measure(label, args, expected):
    if call(*args) != expected:
        raise SystemExit(f"invalid warmup: {label}")
    samples = []
    for _ in range(runs):
        begin = time.perf_counter_ns()
        data = call(*args)
        samples.append((time.perf_counter_ns() - begin) / 1e6)
        if data != expected:
            raise SystemExit(f"unstable output: {label}")
    print(f"{label:12s} median {median(samples):8.2f} ms   "
          f"min {min(samples):8.2f} ms   max {max(samples):8.2f} ms")


with tempfile.TemporaryDirectory(prefix="pathquill-bench-") as home:
    root = Path(home) / "generated"
    root.mkdir()
    for i in range(32):
        folder = root / f"batch-{i:02}"
        folder.mkdir()
        for j in range(32):
            (folder / f"f-{j:02}").write_bytes(bytes([i, j]) * 2048)
    snapshot = ["snapshot", "--root", f"data={root}"]
    old, new = Path(home) / "old", Path(home) / "new"
    old.write_bytes(call(*snapshot))
    for folder in sorted(root.iterdir()):
        (folder / "f-00").write_bytes(b"Z" * 4096)
    current = call(*snapshot)
    new.write_bytes(current)
    diff = ["diff", old, new]
    changes = call(*diff)
    if len(changes.splitlines()) != 32 or len(current.splitlines()) != 1057:
        raise SystemExit("wrong fixture counts")
    print(f"1024 files × 4096 bytes, 32 directories, 32 edits, {runs} measured runs per command")
    print("Wall time includes process start, reads, hashing, NDJSON and pipe capture.")
    filtered = [*snapshot, "--include", "batch-00/**"]
    selected = call(*filtered)
    if len(selected.splitlines()) != 34:
        raise SystemExit("filtered branch produced a wrong count")
    measure("snapshot", snapshot, current)
    measure("one branch", filtered, selected)
    measure("verify", ["verify", new], call("verify", new))
    measure("diff", diff, changes)

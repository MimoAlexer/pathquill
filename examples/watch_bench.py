"""Measure watch scans on an unchanged 16 MiB generated working tree."""

import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

CLI = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
FILES = 64
SIZE = 256 * 1024
SCANS = 8


def measure(root, checkpoint, cached):
    result = subprocess.run(
        [CLI, "watch", "--stats", "--root", f"data={root}", "--interval-ms", "1",
         "--scans", str(SCANS), "--checkpoint", checkpoint] + (["--hash-cache"] if cached else []),
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60,
    )
    stats = list(map(json.loads, result.stderr.splitlines()))
    if result.stdout or len(stats) != SCANS:
        raise SystemExit("unexpected events or missing metrics")
    for i, row in enumerate(stats):
        expected_hits = FILES if cached and i else 0
        if (row["scan"], row["files"], row["cache_hits"], row["bytes_hashed"]) != (
                i + 1, FILES, expected_hits, (FILES - expected_hits) * SIZE):
            raise SystemExit(f"incorrect scan metrics: {row}")
    ms = median(row["elapsed_us"] for row in stats[1:]) / 1000
    mib = sum(row["bytes_hashed"] for row in stats[1:]) / 2**20
    label = "hash cache" if cached else "full reads"
    print(f"{label:12} {ms:8.3f} ms median, {mib:.0f} MiB hashed over {SCANS - 1} steady scans")
    return ms


with tempfile.TemporaryDirectory(prefix="pathquill-cache-") as tmp:
    home = Path(tmp)
    data = home / "files"
    data.mkdir()
    for number in range(FILES):
        (data / f"block-{number}").write_bytes(bytes([number]) * SIZE)
    full, cached = home / "full", home / "cached"
    print(f"{FILES} × {SIZE // 1024} KiB. Each run excludes the first mandatory full scan.")
    normal_ms = measure(data, full, False)
    cached_ms = measure(data, cached, True)
    if full.read_bytes() != cached.read_bytes():
        raise SystemExit("the two checkpoint manifests disagree")
    print("Checkpoints match byte for byte.")
    if cached_ms > 0:
        print(f"Steady-scan time ratio (full / cached) = {normal_ms / cached_ms:.2f}")

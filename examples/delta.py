"""Keep 1 baseline and 2 small deltas. Rebuild without source tree access."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

CLI = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)


def run(*args):
    return subprocess.run([CLI, *args], stdin=subprocess.DEVNULL, capture_output=True,
                          check=True, timeout=20).stdout


with tempfile.TemporaryDirectory(prefix="pq-delta-example-") as temp:
    home = Path(temp)
    base, middle, final = [home / name for name in ("day1", "day2", "day3")]
    first, second, replay = [home / name for name in ("1-2.delta", "2-3.delta", "replayed")]
    with tempfile.TemporaryDirectory(prefix="pq-input-") as generated:
        tree = Path(generated)
        for i in range(250):
            item = tree / f"entry-{i:03}.txt"
            item.write_bytes(f"record-{i:03}\n".encode())
            item.chmod(0o640)
        command = ["snapshot", "--root", f"data={tree}", "--output"]
        run(*command, base)
        (tree / "entry-002.txt").write_bytes(b"new-value!\n")
        run(*command, middle)
        (tree / "entry-125.txt").rename(tree / "final.txt")
        run(*command, final)

    # The original directory no longer exists. Only metadata is reconstructed.
    run("delta", base, middle, "--output", first)
    run("delta", middle, final, "--output", second)
    receipt = json.loads(run("verify", base, first, second))
    if (receipt["deltas"], receipt["entries"], receipt["valid"]) != (2, 250, True):
        raise SystemExit("invalid chain receipt")
    if receipt["target"] != json.loads(final.read_bytes().splitlines()[0])["sha256"]:
        raise SystemExit("wrong verified endpoint")
    run("replay", base, first, second, "--output", replay)
    run("verify", replay)
    if replay.read_bytes() != final.read_bytes() or run("diff", final, replay):
        raise SystemExit("replay mismatch")
    full_size = sum(p.stat().st_size for p in (base, middle, final))
    compact = sum(p.stat().st_size for p in (base, first, second))
    print(json.dumps({"entries": 250, "full_snapshots_bytes": full_size,
                      "baseline_plus_deltas_bytes": compact,
                      "delta_sizes": [p.stat().st_size for p in (first, second)],
                      "verified_deltas": receipt["deltas"], "replay_matches": True}, separators=(",", ":")))

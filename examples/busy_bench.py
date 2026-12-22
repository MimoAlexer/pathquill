"""Exercise the unmodified watch CLI while appending to a generated build artifact."""

import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-build-burst-") as tmp:
        home = Path(tmp)
        tree = home / "build"
        tree.mkdir()
        artifact = tree / "bundle"
        with artifact.open("xb") as out:
            block = b"x" * (1024 * 1024)
            for _ in range(16):
                out.write(block)
        roots = ["--root", "build=build"]
        command = [cli, "watch", *roots, "--stats", "--interval-ms", "50",
                   "--debounce-ms", "0", "--scans", "6", "--unstable-retries", "6",
                   "--checkpoint", "last", "--check"]
        with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as child:
            try:
                if not select.select([child.stderr], [], [], 10)[0]:
                    raise SystemExit("timed out waiting for the initial observation")
                first = json.loads(child.stderr.readline())
                if first["scan"] != 1:
                    raise SystemExit(f"unexpected first poll: {first!r}")
                # Limit both elapsed time and write count. The appending
                # period is shorter than the five remaining poll intervals.
                start = time.monotonic()
                with artifact.open("ab", buffering=0) as writer:
                    for _ in range(160):
                        if time.monotonic() - start > 0.165:
                            break
                        writer.write(b"+" * 4096)
                        time.sleep(0.0015)
                stdout, stderr = child.communicate(timeout=15)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
        if child.returncode != 1:
            raise SystemExit(f"expected a reported write, got {child.returncode}: {stderr!r}")
        metrics = [first, *map(json.loads, stderr.splitlines())]
        if [item["scan"] for item in metrics] != list(range(1, 7)):
            raise SystemExit("successful poll numbers are discontinuous")
        events = list(map(json.loads, stdout.splitlines()))
        if not events or any(row["event"] != "modified" or row["path"] != "bundle"
                             for row in events):
            raise SystemExit("unexpected watch stream")
        final = subprocess.run([cli, "snapshot", *roots], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=10, check=True).stdout
        if (home / "last").read_bytes() != final:
            raise SystemExit("final checkpoint disagrees with a fresh observation")
        saved = json.loads(final.splitlines()[1])
        if events[-1]["after"]["sha256"] != saved["sha256"]:
            raise SystemExit("last event disagrees with the saved digest")
        result = dict(attempt_retries=[row["retries"] for row in metrics],
                      scan_ms=[round(row["elapsed_us"] / 1000, 3) for row in metrics],
                      events=len(events), final_size=saved["size"], checkpoint_matches=True)
        print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()

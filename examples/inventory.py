"""Find the largest artifacts in a saved inventory, after the tree is gone."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pathquill-inventory-") as tmp:
        snapshot = Path(tmp) / "build.ndjson"
        with tempfile.TemporaryDirectory(prefix="inputs-", dir=tmp) as work:
            tree = Path(work)
            for name, size in [("bundle/app.bin", 32768), ("bundle/docs.bin", 4096),
                               ("bundle/debug/cache.bin", 1048576), ("media/logo.bin", 32768),
                               ("media/icon.bin", 512), ("notes.txt", 128)]:
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"X" * size)
                path.chmod(0o644)
            subprocess.run([cli, "snapshot", "--root", f"assets={tree}", "--output", snapshot],
                           check=True, timeout=10)
        if tree.exists():
            raise SystemExit("temporary input still present")

        def query(*options):
            result = subprocess.run(
                [cli, "inspect", snapshot, "--only", "**/*.bin", "--omit", "**/debug", *options],
                capture_output=True, check=True, timeout=10)
            sys.stdout.buffer.write(result.stdout)
            return list(map(json.loads, result.stdout.splitlines()))

        summary, = query("--summary")
        largest = query("--largest", "2")
        if (summary["bytes"], summary["files"]) != (70144, 4):
            raise SystemExit("incorrect inventory totals")
        paths = [item["path"] for item in largest]
        if paths != ["bundle/app.bin", "media/logo.bin"]:
            raise SystemExit("incorrect largest-file ordering")


if __name__ == "__main__":
    main()

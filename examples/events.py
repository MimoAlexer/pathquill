"""Detect true removals and content edits while retaining the full baseline."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pathquill-events-") as temp:
        home = Path(temp)
        tree = home / "release"
        tree.mkdir()
        binding = ["--root", "pkg=release"]

        def run(*args, code=0):
            result = subprocess.run([cli, *args], cwd=home, capture_output=True, timeout=10)
            if result.returncode != code or result.stderr:
                raise SystemExit(f"{args} returned {result.returncode} {result.stderr!r}")
            return result.stdout

        for name in ("guide", "legacy", "logo", "mode"):
            item = tree / name
            item.write_bytes(name.encode())
            item.chmod(0o640)
        run("snapshot", *binding, "--output", "base")
        (tree / "legacy").unlink()
        (tree / "guide").write_bytes(b"edited")
        (tree / "logo").rename(tree / "new-logo")
        (tree / "mode").chmod(0o600)

        # Pair the rename first, then show only true disappearances.
        removed = run("check", "base", *binding, "--moves", "--event", "removed",
                      "--checkpoint", "now", code=1)
        if json.loads(removed)["path"] != "legacy":
            raise SystemExit("rename was incorrectly reported as a deletion")
        edited = run("diff", "--event", "modified", "--ignore-mode", "base", "now")
        if json.loads(edited)["path"] != "guide":
            raise SystemExit("permission-only change leaked into the content report")
        if run("check", "now", *binding):
            raise SystemExit("filtered report failed to capture the entire state")
        sys.stdout.buffer.write(removed + edited)


if __name__ == "__main__":
    main()

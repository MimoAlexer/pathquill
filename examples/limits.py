"""Publish an overdue edit, then stop and checkpoint after an idle poll."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pathquill-limits-") as tmp:
        home = Path(tmp)
        root = home / "input"
        root.mkdir()
        item = root / "build.log"
        item.write_bytes(b"started\n")
        item.chmod(0o640)
        binding = ["--root", "build=input"]

        def run(*args):
            return subprocess.run([cli, *args], cwd=home, capture_output=True, check=True,
                                  stdin=subprocess.DEVNULL, timeout=10)

        run("snapshot", *binding, "--output", "base")
        item.write_bytes(b"finished\n")
        watch = run("watch", *binding, "--from", "base", "--checkpoint", "latest",
                    "--stats", "--debounce-ms", "5000", "--interval-ms", "40",
                    "--max-delay-ms", "30", "--idle-ms", "30", "--scans", "8")
        event = json.loads(watch.stdout)
        polls = [json.loads(row)["scan"] for row in watch.stderr.splitlines()]
        if (event["event"], event["path"], event["scan"], polls) != (
                "modified", "build.log", 2, [1, 2, 3]):
            raise SystemExit("unexpected deadline or idle exit")
        if (home / "latest").read_bytes() != run("snapshot", *binding).stdout:
            raise SystemExit("checkpoint and observed state disagree")
        if run("check", "latest", *binding).stdout:
            raise SystemExit("unexpected change after the idle checkpoint")
        sys.stdout.buffer.write(watch.stdout)


if __name__ == "__main__":
    main()

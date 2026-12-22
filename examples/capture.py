"""Capture one live observation as metadata while reporting only app changes."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pathquill-check-save-") as tmp:
        home = Path(tmp)
        app, data = home / "app", home / "data"
        app.mkdir()
        data.mkdir()
        source = app / "index.txt"
        source.write_bytes(b"index-v1")
        source.chmod(0o640)
        for i in range(40):
            item = data / f"row-{i:02}"
            item.write_bytes(bytes([i]))
            item.chmod(0o600)
        roots = ["--root", "app=app", "--root", "data=data"]

        def call(*args, code=0):
            proc = subprocess.run([cli, *args], capture_output=True, cwd=home,
                                  stdin=subprocess.DEVNULL, timeout=10)
            if proc.returncode != code:
                raise SystemExit(f"{args} failed with {proc.returncode} {proc.stderr!r}")
            return proc

        call("snapshot", *roots, "--output", "base")
        source.write_bytes(b"index-v2")
        (data / "row-11").write_bytes(b"updated")
        check = call("check", "base", *roots, "--label", "app", "--stats",
                     "--delta-output", "change", code=1)
        metrics = json.loads(check.stderr)
        event = json.loads(check.stdout)
        if (metrics["scan"], metrics["files"], event["root"], event["path"]) != (
                1, 41, "app", "index.txt"):
            raise SystemExit("unexpected observation or report")
        step = json.loads((home / "change").read_bytes().splitlines()[0])
        if step["changes"] != 2:
            raise SystemExit("filtered changes did not survive the full delta")

        # Advance the saved baseline without rescanning. A later update to
        # the filesystem is distinct from the observation in the report.
        source.write_bytes(b"index-v3")
        call("replay", "base", "change", "--output", "observed")
        saved = call("diff", "--label", "app", "base", "observed")
        if saved.stdout != check.stdout:
            raise SystemExit("replayed state does not match the live report")
        later = call("check", "observed", *roots, "--checkpoint", "latest", code=1)
        if json.loads(later.stdout)["before"] != event["after"]:
            raise SystemExit("saved observation drifted")
        if call("check", "latest", *roots).stdout:
            raise SystemExit("fresh checkpoint did not match")
        sys.stdout.buffer.write(check.stdout + later.stdout)


if __name__ == "__main__":
    main()

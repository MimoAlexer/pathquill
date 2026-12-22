"""Keep a complete baseline when a build exceeds its logical file-size budget."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-budget-") as tmp:
        home = Path(tmp)
        app, logs = home / "app", home / "logs"
        app.mkdir()
        logs.mkdir()
        (app / "payload").write_bytes(b"x" * 1024)
        os.link(app / "payload", app / "alias")
        (app / "pointer").symlink_to("payload")
        (logs / "ignored.tmp").write_bytes(b"x" * 4096)
        roots = ["--root", "app=app", "--root", "logs=logs"]

        def run(*args, status=0):
            result = subprocess.run([cli, *args], cwd=home, capture_output=True, timeout=12,
                                    stdin=subprocess.DEVNULL)
            if result.returncode != status:
                raise SystemExit(f"{args} returned {result.returncode}: {result.stderr!r}")
            return result

        capture = ["snapshot", *roots, "--exclude", "**/*.tmp"]
        expected = run(*capture).stdout
        run(*capture, "--limit-entries", "3", "--limit-bytes", "2048",
            "--limit-file-bytes", "1024", "--output", "base")
        if (home / "base").read_bytes() != expected:
            raise SystemExit("adding scan limits changed the saved policy")
        (logs / "new").write_bytes(b"+")
        scoped = ["check", "base", *roots, "--label", "app", "--checkpoint", "next", "--stats"]
        failed = run(*scoped, "--limit-bytes", "2048", status=2)
        if (failed.stdout or b"--limit-bytes" not in failed.stderr or
                (home / "next").exists() or (home / "base").read_bytes() != expected):
            raise SystemExit("failed scan leaked a partial observation")
        accepted = run(*scoped, "--limit-bytes", "2049")
        metrics = json.loads(accepted.stderr)
        if accepted.stdout or (home / "next").read_bytes() != run(*capture).stdout:
            raise SystemExit("scoped check failed to preserve full state")
        if metrics["bytes_hashed"] != 2049 or metrics["entries"] != 4:
            raise SystemExit(f"unexpected accepted totals: {metrics!r}")
        print(json.dumps(dict(first_budget=2048, rejected_bytes=2049, base_preserved=True,
                              accepted_budget=2049, checkpoint_entries=metrics["entries"]),
                         separators=(",", ":")))


if __name__ == "__main__":
    main()

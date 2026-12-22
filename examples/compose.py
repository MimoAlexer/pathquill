"""Combine two saved builds, leave out test logs and check a relocated release."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-compose-") as tmp:
        home = Path(tmp)
        ui, service, logs = (home / name for name in ("frontend", "backend", "logs"))
        for directory in (ui, service, logs):
            directory.mkdir()
        (ui / "release.json").write_bytes(b'{"site":1}\n')
        (ui / "index.txt").write_bytes(b"Ready\n")
        (service / "release.json").write_bytes(b'{"api":1}\n')
        (service / "config.json").write_bytes(b'{"workers":2}\n')
        (logs / "test.txt").write_bytes(b"passed\n")

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p.stdout

        # Capture compatible policies under separate build labels.
        filters = ("--include", "**/*.json", "--include", "**/*.txt")
        run("snapshot", "--root", "client=frontend", "--root", "tests=logs",
            *filters, "--output", "client.pq")
        run("snapshot", "--root", "server=backend", *filters, "--output", "server.pq")

        # Both original build paths are gone before offline composition.
        ui.rename(home / "site")
        service = service.rename(home / "api")
        run("compose", "--label", "client", "--label", "server",
            "--rename", "client=web", "--rename", "server=api",
            "--output", "release.pq", "client.pq", "server.pq")
        receipt = json.loads(run("verify", "release.pq"))
        if receipt["valid"] is not True or receipt["entries"] != 4:
            raise SystemExit("expected four release files with no test logs")

        roots = ("--root", "web=site", "--root", "api=api")
        direct = run("snapshot", *roots, *filters)
        if (home / "release.pq").read_bytes() != direct or run("check", "release.pq", *roots):
            raise SystemExit("the composed release differs from the relocated builds")

        (service / "config.json").write_bytes(b'{"workers":4}\n')
        report = run("check", "release.pq", *roots, status=1)
        event = json.loads(report)
        if (event["root"], event["path"], event["event"]) != ("api", "config.json", "modified"):
            raise SystemExit("expected one API configuration edit")
        sys.stdout.buffer.write(report)


if __name__ == "__main__":
    main()

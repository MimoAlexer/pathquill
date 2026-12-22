"""Find a rolled-back release and a temporary lock using only a baseline and deltas."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-steps-") as tmp:
        home = Path(tmp).resolve()

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p.stdout

        with tempfile.TemporaryDirectory(dir=home) as build:
            release = Path(build) / "release"
            release.mkdir()
            active = Path(build) / "active.pq"
            capture = ("snapshot", "--root", f"app={release}", "--output")
            channel = release / "channel.txt"
            channel.write_bytes(b"stable\n")
            run(*capture, "base.pq")
            channel.write_bytes(b"preview\n")
            (release / "deploy.lock").write_bytes(b"busy\n")
            run(*capture, active)

            # Two unchanged observations reuse the same identity delta.
            run("delta", "base.pq", active, "--output", "start.delta")
            run("delta", active, active, "--output", "idle.delta")
            run("delta", active, "base.pq", "--output", "rollback.delta")
            expanded = run("history", "base.pq", active, active, active, "base.pq",
                           "--check", status=1)

        # The original files and the intermediate snapshot are gone.
        steps = ("start.delta", "idle.delta", "idle.delta", "rollback.delta")
        compact = json.loads(run("squash", "base.pq", *steps))
        if compact["changes"] != 0:
            raise SystemExit("the rollback should leave no endpoint changes")

        history = ("history", "base.pq", "--step", "start.delta", "--step", "idle.delta",
                   "--step", "idle.delta", "--step", "rollback.delta")
        detail = run(*history, "--check", status=1)
        rows = [json.loads(line) for line in detail.splitlines()]
        found = [(r["path"], r["net"], r["first_step"], r["last_step"]) for r in rows]
        if detail != expanded or found != [("channel.txt", "restored", 1, 4),
                                           ("deploy.lock", "transient", 1, 4)]:
            raise SystemExit("the delta history missed a transition")
        summary = json.loads(run(*history, "--summary"))
        if (summary["snapshots"], summary["changes"], summary["net_changes"]) != (5, 4, 0):
            raise SystemExit("expected five observations and four changes")
        sys.stdout.buffer.write(detail)


if __name__ == "__main__":
    main()

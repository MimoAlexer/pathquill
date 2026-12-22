"""Stop a report at the first selected edit and verify the complete checkpoint."""

import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-report-") as tmp:
        home = Path(tmp)
        pages, logs = home / "pages", home / "logs"
        pages.mkdir()
        logs.mkdir()
        main_file = pages / "index.txt"
        main_file.write_bytes(b"first\n")
        main_file.chmod(0o644)
        log = logs / "state.txt"
        log.write_bytes(b"before\n")
        roots = ["--root", "app=pages", "--root", "log=logs"]

        def run(*args):
            return subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                  check=True, capture_output=True, timeout=10).stdout

        run("snapshot", *roots, "--include", "**/*.txt", "--output", "before")
        # Changes made offline are captured on resume, but neither is a
        # selected content edit. The later report should use the new mode.
        main_file.chmod(0o600)
        log.write_bytes(b"offline update\n")
        replacement = home / "new"
        replacement.write_bytes(b"published\n")
        replacement.chmod(0o600)
        cmd = [cli, "watch", *roots, "--from", "before", "--checkpoint", "latest",
               "--label", "app", "--only", "**/*.txt", "--event", "modified",
               "--ignore-mode", "--check", "--until-change", "--stats", "--hash-cache",
               "--interval-ms", "80", "--debounce-ms", "1", "--scans", "40"]
        with subprocess.Popen(cmd, cwd=home, stdin=subprocess.DEVNULL, bufsize=0,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                # Synchronize on full live observations, without guessing
                # when the initial mode-only change will have settled.
                for poll in (1, 2):
                    if not select.select([child.stderr], [], [], 8)[0]:
                        raise SystemExit("timed out waiting for watch startup")
                    first = json.loads(child.stderr.readline())
                    if first["scan"] != poll:
                        raise SystemExit("unexpected initial scan number")
                replacement.replace(main_file)
                data, remaining = child.communicate(timeout=10)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
        if child.returncode != 1:
            raise SystemExit(f"expected a selected change, received {child.returncode}: {remaining!r}")
        polls = [json.loads(line)["scan"] for line in remaining.splitlines()]
        event = json.loads(data)
        if (event["root"], event["path"], event["event"], event["before"]["mode"]) != (
                "app", "index.txt", "modified", "0600"):
            raise SystemExit(f"unexpected settled change {event!r}")
        if not polls or event["scan"] != polls[-1] or polls[-1] < 4:
            raise SystemExit("watch did not stop after its first matching poll")
        if (home / "latest").read_bytes() != run("snapshot", *roots, "--include", "**/*.txt"):
            raise SystemExit("checkpoint failed to capture the complete observation")
        if run("watch", *roots, "--from", "latest", "--scans", "1",
               "--check", "--debounce-ms", "0"):
            raise SystemExit("an unselected edit reappeared on resume")
        sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()

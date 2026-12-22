"""Extend one local metadata history from live checks and resumed watches."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-steps-") as tmp:
        home = Path(tmp)

        def run(*args, code=0):
            p = subprocess.run([binary, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode != code:
                raise SystemExit(f"{args}: exit {p.returncode} {p.stderr!r}")
            return p.stdout

        # Only the base and the three metadata steps need to persist.
        with tempfile.TemporaryDirectory(dir=home) as folder:
            root = Path(folder)
            binding = ("--root", f"release={root}")
            policy = ("--include", "**/*.txt")
            private = root / "internal.txt"
            notes = root / "notes.txt"
            notes.write_bytes(b"draft\n")
            private.write_bytes(b"revision 1\n")
            for i in range(126):
                (root / f"stable-{i:03}.txt").write_bytes(f"part {i}\n".encode())
            (root / "outside-filter.log").write_bytes(b"excluded")
            run("snapshot", *binding, *policy, "--output", "base")

            notes.write_bytes(b"ready\n")
            run("check", "base", *binding, "--delta-output", "one", code=1)
            resumed = ("watch", "--from", "base", *binding, "--scans", "1",
                       "--debounce-ms", "0", "--only", "notes.txt", "--check")
            private.write_bytes(b"revision 2\n")
            if run(*resumed, "--step", "one", "--delta-output", "two"):
                raise SystemExit("a hidden edit reached the selected report")

            # The notes return to the original bytes, so comparing directly
            # with base would miss this change from the second endpoint.
            notes.write_bytes(b"draft\n")
            events = run("check", "base", *binding, "--step", "one", "--step", "two",
                         "--delta-output", "three", code=1)
            event = json.loads(events)
            if (event["path"], event["event"]) != ("notes.txt", "modified"):
                raise SystemExit("the final live check used the wrong endpoint")
            steps = ("--step", "one", "--step", "two", "--step", "three")
            if run(*resumed, *steps, "--checkpoint", "settled"):
                raise SystemExit("resuming the entire chain repeated an event")
            expected = run("snapshot", *binding, *policy)
            if (home / "settled").read_bytes() != expected:
                raise SystemExit("the settled checkpoint differs from the live capture")

        chain = ("base", "one", "two", "three")
        receipt = json.loads(run("verify", *chain))
        if receipt["deltas"] != 3 or receipt["entries"] != 128:
            raise SystemExit("unexpected chain receipt")
        if run("replay", *chain) != expected:
            raise SystemExit("the chain did not replay to the settled inventory")
        if json.loads(run("diff", "base", "settled"))["path"] != "internal.txt":
            raise SystemExit("the restored notes should cancel from the endpoint diff")
        print(json.dumps(dict(files=receipt["entries"], steps=receipt["deltas"],
                              last_step=event["path"], net_change="internal.txt",
                              delta_bytes=sum((home / item).stat().st_size for item in chain[1:]),
                              snapshot_bytes=len(expected), replay_matches=True),
                         separators=(",", ":")))


if __name__ == "__main__":
    main()

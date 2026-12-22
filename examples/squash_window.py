"""Recover an earlier file inventory while leaving the deployed files in place."""

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=15)
        if p.returncode:
            raise SystemExit(f"{args[0]} failed with status {p.returncode} {p.stderr!r}")
        return p.stdout

    deployed = home / "deployed"
    later, reverse = home / "deployed.pq", home / "recover.delta"
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        work = Path(tmp)
        record = work / "record"
        record.mkdir()
        saved, steps = {}, {}
        for scan, title in [(0, "Draft"), (3, "Stable"), (8, "Preview"), (13, "Release"), (21, "Next")]:
            tree = deployed if scan == 13 else work / str(scan)
            tree.mkdir()
            (tree / "index.txt").write_bytes((title + "\n").encode())
            for i in range(48):
                revision = 2 if scan == 8 else 1
                (tree / f"page-{i:02}.txt").write_bytes(f"Page {i}, revision {revision}\n".encode())
            if scan == 3:
                (tree / "legacy.txt").write_bytes(b"Old instructions\n")
            if scan == 8:
                (tree / "preview.lock").write_bytes(b"Review pending\n")
            if scan >= 13:
                (tree / "release.txt").write_bytes(b"Release notes\n")
            path = record / "base.pq" if not scan else later if scan == 13 else work / f"{scan}.pq"
            run("snapshot", "--root", f"docs={tree}", "--output", path)
            if saved:
                steps[scan] = record / f"step-{scan:020d}.delta"
                run("delta", saved[max(saved)], path, "--output", steps[scan])
            saved[scan] = path

        # The bounds select scans 3 and 13. The seal also covers the initial setup.
        prefix = ("--recording", record, "--through-scan", "14")
        seal = work / "prefix.seal"
        run("seal", *prefix, "--output", seal)
        window = ("squash", *prefix, "--after-scan", "5", "--expect-seal", seal)
        if run(*window) != run("delta", saved[3], later):
            raise SystemExit("unexpected forward window")
        if run(*window, "--reverse", "--stream-steps", "--output", reverse):
            raise SystemExit("private output also wrote to standard output")
        compact = reverse.read_bytes()
        if (reverse.lstat().st_mode != (stat.S_IFREG | 0o600) or
                compact != run("delta", later, saved[3]) or
                compact != run("squash", saved[3], steps[8], steps[13], "--reverse")):
            raise SystemExit("unexpected reverse delta or permissions")
        header, *rows = map(json.loads, compact.splitlines())
        edits = [(r["path"], r["op"]) for r in rows]
        if header["changes"] != 3 or edits != [("index.txt", "put"), ("legacy.txt", "put"), ("release.txt", "drop")]:
            raise SystemExit("temporary preview edits leaked into the reverse delta")
        original_bytes = steps[8].stat().st_size + steps[13].stat().st_size
        earlier_digest = hashlib.sha256(saved[3].read_bytes()).digest()

    # Only the deployed snapshot and reverse delta are needed to rebuild the metadata.
    # File bodies require a separate backup. Replay never writes to the deployed tree.
    recovered = home / "earlier.pq"
    run("replay", later, reverse, "--output", recovered)
    if hashlib.sha256(recovered.read_bytes()).digest() != earlier_digest or len(compact) >= original_bytes:
        raise SystemExit("expected a compact reconstruction of the earlier inventory")
    if run("snapshot", "--root", f"docs={deployed}") != later.read_bytes():
        raise SystemExit("the deployed files changed")
    return dict(inventory_recovered=True, live_files_unchanged=True, inventory_edits=edits,
                window_delta_bytes=original_bytes, reverse_delta_bytes=len(compact))


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-squash-window-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

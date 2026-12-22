"""Detect a missing rollback by checking a backup against a separately saved seal."""

import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from history_by_step import demo as make_release


def demo(cli, home):
    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    make_release(cli, home)  # Preview at scan 2, hold at 7, rollback at 11.
    archive, trusted, backup = (home / name for name in ("archive", "trusted", "backup"))
    trusted.mkdir(mode=0o700)
    backup.mkdir()

    # In practice, protect these reference files separately from the backup.
    def approve(name, count, last, *options):
        path = trusted / name
        if run("seal", "--recording", archive, *options, "--output", path):
            raise SystemExit("the saved seal should have no standard output")
        seal = json.loads(path.read_bytes())
        if (seal["schema"], seal["deltas"], seal["last_scan"]) != (
                "pathquill.recording-seal.v1", count, last):
            raise SystemExit("unexpected recording seal")
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise SystemExit("expected a private reference file")
        return path

    full = approve("release.seal", 3, 11, "--stream-steps")
    hold = approve("hold.seal", 2, 7, "--through-scan", "7")
    if run("seal", "--recording", archive) != full.read_bytes():
        raise SystemExit("ordinary and streamed seals differ")

    # Simulate a transfer that stopped after the hold. Leave the source intact.
    for name in ("base.pq", f"step-{2:020d}.delta", f"step-{7:020d}.delta"):
        shutil.copyfile(archive / name, backup / name)
    received = ("--recording", backup)
    receipt = json.loads(run("verify", *received))
    if not receipt["valid"] or receipt["deltas"] != 2:
        raise SystemExit("the partial copy should be internally consistent")
    if run("verify", *received, "--expect-seal", full, status=2):
        raise SystemExit("a seal mismatch should not return a success receipt")
    rejected = home / "unapproved.pq"
    if run("replay", *received, "--expect-seal", full, "--output", rejected, status=2) or rejected.exists():
        raise SystemExit("a rejected transfer published a snapshot")

    # The same copy is sufficient for a separate request to inspect the hold.
    prior = run("replay", *received, "--through-scan", "7", "--expect-seal", hold)
    latest = run("replay", "--recording", archive, "--expect-seal", full)
    if prior != (home / "hold.pq").read_bytes() or latest != (home / "restored.pq").read_bytes():
        raise SystemExit("the approved inventories do not match the reference builds")
    return dict(backup_valid=True, copied_steps=receipt["deltas"], expected_steps=3,
                missing_rollback_detected=True, approved_hold_scan=7, complete_scan=11)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-seal-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

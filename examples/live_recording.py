"""Resume a release watch after downtime and keep the second session independent."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    def members(directory):
        return {path.name: path.read_bytes() for path in directory.iterdir()}

    site, second = home / "site", home / "second"
    site.mkdir()
    second.mkdir()
    roots = ("--root", "web=site")
    capture = ("snapshot", *roots, "--include", "*.txt")
    watch = ("watch", *roots, "--scans", "1", "--debounce-ms", "0")
    version = site / "release.txt"
    version.write_bytes(b"v1\n")

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        work = Path(tmp)
        first, seed = work / "first", work / "seed.pq"
        first.mkdir()
        run(*capture, "--output", seed)
        version.write_bytes(b"v2\n")
        initial = json.loads(run(*watch, "--from", seed, "--record-steps", first))
        if (initial["scan"], initial["path"], initial["event"]) != (1, "release.txt", "modified"):
            raise SystemExit("expected the release update in session one")
        original = members(first)
        tip = run(*capture)
        if run("check", "--recording", first, *roots):
            raise SystemExit("check repeated the already recorded release update")

        # While offline, a notice was published and the ignored cache changed.
        (site / "notice.txt").write_bytes(b"Maintenance on Sunday\n")
        (site / "build.cache").write_bytes(b"local only\n")
        delta = work / "downtime.delta"
        checked = json.loads(run("check", "--recording", first, *roots,
                                 "--delta-output", delta, status=1))
        if (checked["root"], checked["path"], checked["event"]) != ("web", "notice.txt", "added"):
            raise SystemExit("expected only the new notice")
        resumed = json.loads(run(*watch, "--recording", first, "--record-steps", second))
        if resumed.pop("scan") != 1 or resumed != checked:
            raise SystemExit("the resumed watch and live check disagree")
        if members(first) != original:
            raise SystemExit("resuming changed the original recording")
        if members(second) != {"base.pq": tip, f"step-{1:020d}.delta": delta.read_bytes()}:
            raise SystemExit("the continuation must start at release v2 and capture only downtime")

    # The first recording, seed and standalone delta are now gone.
    if run("check", "--recording", second, *roots):
        raise SystemExit("the second session repeated an edit")
    if run("replay", "--recording", second) != run(*capture):
        raise SystemExit("the standalone recording differs from a fresh capture")
    receipt = json.loads(run("verify", "--recording", second))
    if not receipt["valid"] or (receipt["deltas"], receipt["entries"]) != (1, 2):
        raise SystemExit("unexpected continuation receipt")
    return dict(first_edit=initial["path"], downtime_edit=checked["path"],
                original_unchanged=True, standalone_replay=True, repeated_edits=0)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-live-recording-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

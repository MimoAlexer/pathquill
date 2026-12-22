"""Catch a release guide that changed from a regular copy to a symbolic link."""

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
        return p

    # Both editions contain the same guide bytes. The delivery method changed.
    guide = b"Release guide\n"
    for version in ("before", "after"):
        tree = home / version
        tree.mkdir()
        (tree / "guide.txt").write_bytes(guide)
        (tree / "build.id").write_bytes(version.encode())
        if version == "before":
            (tree / "current.txt").write_bytes(guide)
        else:
            (tree / "current.txt").symlink_to("guide.txt")
            (tree / "assets").mkdir()
        run("snapshot", "--root", f"docs={version}", "--output", version + ".pq")

    diff = ("diff", "before.pq", "after.pq", "--check")
    alert = ("--kind", "symlink", "--event", "replaced")
    report = run(*diff, *alert, status=1).stdout
    edit = json.loads(report)
    if (edit["path"], edit["event"], edit["before"]["kind"], edit["after"]["kind"],
            edit["after"]["target"]) != ("current.txt", "replaced", "file", "symlink", "guide.txt"):
        raise SystemExit("expected the stored alias target and a regular-file predecessor")

    # Either endpoint matches. Naming both kinds still produces one replacement.
    for kinds in (("--kind", "file"), ("--kind", "file", "--kind", "symlink")):
        if run(*diff, *kinds, "--event", "replaced", status=1).stdout != report:
            raise SystemExit("the replacement should match either endpoint exactly once")
    combined = run(*diff, "--kind", "dir", "--kind", "symlink", status=1)
    if [r["path"] for r in map(json.loads, combined.stdout.splitlines())] != ["assets", "current.txt"]:
        raise SystemExit("expected both the new directory and the alias")
    if run(*diff, "--kind", "dir", "--event", "replaced").stdout:
        raise SystemExit("no directory was replaced")

    roots = ("--root", "docs=after")
    if run("check", "before.pq", *roots, *alert, status=1).stdout != report:
        raise SystemExit("live and saved replacements differ")
    watched = run("watch", *roots, "--from", "before.pq", *alert, "--debounce-ms", "0",
                  "--debounce-stats", "--scans", "1", "--check", "--checkpoint", "reviewed.pq", status=1)
    metrics = json.loads(watched.stderr)
    if json.loads(watched.stdout) != dict(edit, scan=1) or (metrics["settled"], metrics["selected"]) != (3, 1):
        raise SystemExit("expected one visible replacement among three settled changes")
    if (home / "reviewed.pq").read_bytes() != (home / "after.pq").read_bytes() or (
            run("check", "reviewed.pq", *roots).stdout):
        raise SystemExit("the checkpoint missed a hidden build ID or directory change")

    # Simulate a rollback offline. A symlink also matches when it is the former kind.
    history = run("history", "before.pq", "after.pq", "before.pq", "--transitions", *alert, "--check", status=1)
    rows = list(map(json.loads, history.stdout.splitlines()))
    if [(r["step"], r["path"], r["before"], r["after"]) for r in rows] != [
            (1, "current.txt", edit["before"], edit["after"]), (2, "current.txt", edit["after"], edit["before"])]:
        raise SystemExit("expected the alias change and its reversal")
    return dict(replaced=edit["path"], link_target=edit["after"]["target"],
                visible=metrics["selected"], checkpointed_changes=metrics["settled"], rollback_detected=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-kind-events-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

"""Review a staged documentation deployment directly against a local release."""

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def demo(cli, home):
    guide = b"Install the package and run setup.\n"
    for side, name in (("deployed", "install.txt"), ("staged", "setup.txt")):
        docs = home / side / "site" / "help"
        ops = home / side / "ops" / "help"
        docs.mkdir(parents=True)
        ops.mkdir(parents=True)
        (docs / name).write_bytes(guide)
        (docs / name).chmod(0o644)
        (docs / "current.txt").symlink_to(name)
        (docs / "cache.txt").write_bytes(guide)
        for extra in (docs / "internal.txt", docs.parent / "build.txt", ops / "runbook.txt"):
            extra.write_bytes(side.encode())

    # Capture excludes a duplicate cached copy. Report filters then narrow the review.
    compare = ("compare", "--left", "web=deployed/site", "--left", "ops=deployed/ops",
               "--right", "ops=staged/ops", "--right", "web=staged/site", "--jobs", "2",
               "--include", "**/*.txt", "--exclude", "**/cache.txt",
               "--label", "web", "--only", "help/**", "--omit", "help/internal.txt", "--moves")

    def run(*args, status=0):
        p = subprocess.run([cli, *compare, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"compare expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    file = dict(kind="file", mode="0644", size=len(guide), sha256=hashlib.sha256(guide).hexdigest())
    link = dict(schema="pathquill.change.v1", root="web", path="help/current.txt",
                event="modified", before=dict(kind="symlink", mode="0777", target="install.txt"),
                after=dict(kind="symlink", mode="0777", target="setup.txt"))
    move = dict(schema="pathquill.change.v1", root="web", path="help/setup.txt",
                event="moved", from_path="help/install.txt", basis="unique-file-content",
                before=file, after=file)
    expected = b"".join(json.dumps(row, separators=(",", ":")).encode() + b"\n"
                        for row in (link, move))
    if run() != expected:
        raise SystemExit("expected a retargeted link and one unchanged guide under its new name")
    report = home / "review.ndjson"
    if run("--check", "--output", report, status=1) or report.read_bytes() != expected:
        raise SystemExit("saved review differs from the direct comparison")
    if stat.S_IMODE(report.stat().st_mode) != 0o600:
        raise SystemExit("the saved report should be private")

    # A paired rename needs no separate removal action.
    if run("--event", "removed", "--check"):
        raise SystemExit("the move was reported as a removal")
    summary = json.loads(run("--summary", "--check", status=1))
    if summary != dict(schema="pathquill.summary.v1", root="web", changes=2,
                       added=0, removed=0, modified=1, replaced=0, moved=1,
                       files_before=1, files_after=1, bytes_before=len(guide),
                       bytes_after=len(guide), bytes_delta=0):
        raise SystemExit("the link or cached copy affected file totals")
    return dict(guide_moved_from=move["from_path"], guide_moved_to=move["path"],
                link=link["path"], target=link["after"]["target"], bytes_delta=summary["bytes_delta"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-compare-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

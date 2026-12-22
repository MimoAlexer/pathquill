"""Trace a release alias and a temporary permission change after both were restored."""

import hashlib
import json
from pathlib import Path
import stat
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

    record = home / "record"
    record.mkdir()
    stable, preview = b"track=stable\n", b"track=preview\n"
    # Each build has a release alias and a configuration file.
    builds = [(0, "preview.txt", 0o644, preview), (3, "stable.txt", 0o600, stable),
              (8, "preview.txt", 0o644, stable), (13, "stable.txt", 0o644, preview),
              (19, "stable.txt", 0o600, stable), (27, "preview.txt", 0o644, preview)]
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        saved = []
        for scan, target, mode, data in builds:
            tree = Path(tmp) / str(scan)
            tree.mkdir()
            (tree / "stable.txt").write_bytes(stable)
            (tree / "preview.txt").write_bytes(preview)
            (tree / "current").symlink_to(target)
            (tree / "deploy.cfg").write_bytes(data)
            (tree / "deploy.cfg").chmod(mode)
            path = Path(tmp) / f"{scan}.pq" if scan else record / "base.pq"
            run("snapshot", "--root", f"app={tree}", "--output", path)
            if saved:
                run("delta", saved[-1], path, "--output", record / f"step-{scan:020d}.delta")
            saved.append(path)
        if run("diff", saved[1], saved[4], "--check"):
            raise SystemExit("expected a complete rollback")

    def config(mode, data):
        return dict(kind="file", mode=mode, size=len(data), sha256=hashlib.sha256(data).hexdigest())

    def edit(step, scan, path, before, after):
        row = dict(schema="pathquill.history-transition.v1", step=step, scan=scan, root="app",
                   path=path, event="modified", before=before, after=after)
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    old = dict(kind="symlink", mode="0777", target="stable.txt")
    temporary = dict(kind="symlink", mode="0777", target="preview.txt")
    original, wider = config("0600", stable), config("0644", stable)
    changed = config("0644", preview)
    redirects = edit(1, 8, "current", old, temporary) + edit(2, 13, "current", temporary, old)
    permissions = edit(1, 8, "deploy.cfg", original, wider)
    contents = edit(2, 13, "deploy.cfg", wider, changed) + edit(3, 19, "deploy.cfg", changed, original)

    # The window starts at scan 3. Local steps 1, 2 and 3 retain their original scan numbers.
    history = ("history", "--recording", record, "--after-scan", "5", "--through-scan", "20",
               "--transitions", "--net", "restored", "--check")
    audit = home / "audit.ndjson"
    if run(*history, "--stream-steps", "--output", audit, status=1):
        raise SystemExit("the saved report should leave standard output empty")
    if audit.lstat().st_mode != (stat.S_IFREG | 0o600) or audit.read_bytes() != redirects + permissions + contents:
        raise SystemExit("expected two alias changes and three configuration changes")

    # The mode-only edit qualifies deploy.cfg for the threshold, then drops out of the report.
    visible = run(*history, "--event", "modified", "--ignore-mode", "--min-changes", "3", status=1)
    if visible != contents or run(*history, "--event", "removed"):
        raise SystemExit("unexpected transition filtering or status")
    return dict(endpoint_changes=0, temporary_target=temporary["target"], wider_mode_at_scan=8,
                content_edit_scans=[json.loads(line)["scan"] for line in visible.splitlines()])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-transitions-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

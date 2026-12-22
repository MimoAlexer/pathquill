"""Audit a rolled-back guide release after the original build trees are gone."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(home, run):
    pages = 96
    with tempfile.TemporaryDirectory(dir=home) as scratch:
        for release in ("before", "preview", "after"):
            tree = Path(scratch) / release
            guide = tree / "guide"
            guide.mkdir(parents=True)
            revision = "draft" if release == "preview" else "stable"
            for i in range(pages):
                (guide / f"{i:03}.txt").write_bytes(f"Chapter {i}, {revision}\n".encode())
            if release == "preview":
                (guide / "review.txt").write_bytes(b"Pending editorial review\n")
            status = b"Guide rolled back\n" if release == "after" else b"Online\n"
            (tree / "status.txt").write_bytes(status)
            run("snapshot", "--root", f"site={tree}", "--output", release + ".pq")

    # A second observation of the preview saw no changes. It still counts.
    snapshots = ("before.pq", "preview.pq", "preview.pq", "after.pq")
    steps = []
    for old, new, step in zip(snapshots, snapshots[1:], ("publish", "idle", "rollback")):
        run("delta", old, new, "--output", step + ".delta")
        steps.extend(("--step", step + ".delta"))
    stream = ("history", "before.pq", *steps, "--stream-steps")
    if run("history", *snapshots, "--output", "reference.ndjson"):
        raise SystemExit("expected the ordinary report only in the saved file")
    if run(*stream, "--output", "audit.ndjson"):
        raise SystemExit("expected the streamed report only in the saved file")
    audit = (home / "audit.ndjson").read_bytes()
    if audit != (home / "reference.ndjson").read_bytes():
        raise SystemExit("the streamed audit differs from full snapshot history")
    rows = [(r["path"], r["net"], r["first_step"], r["last_step"])
            for r in map(json.loads, audit.splitlines())]
    expected = [(f"guide/{i:03}.txt", "restored", 1, 3) for i in range(pages)]
    expected.extend([("guide/review.txt", "transient", 1, 3), ("status.txt", "modified", 3, 3)])
    if rows != expected:
        raise SystemExit("the audit missed a guide change or the retained status update")

    # The guide looks unchanged at the endpoints. Its history still triggers --check.
    scope = ("--only", "guide/**", "--check")
    if run("diff", "before.pq", "after.pq", *scope):
        raise SystemExit("the guide rollback was incomplete")
    summary = json.loads(run(*stream, "--summary", *scope, status=1))
    if summary != dict(schema="pathquill.history-summary.v1", root="site", snapshots=4,
                       paths=pages + 1, changes=2 * pages + 2, added=1, removed=1,
                       modified=2 * pages, replaced=0, net_changes=0, restored=pages, transient=1):
        raise SystemExit("unexpected guide activity")
    return dict(audit_paths=len(rows), audit_matches=True, retained="status.txt", guide=summary)


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-stream-history-") as tmp:
        home = Path(tmp).resolve()

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p.stdout

        print(json.dumps(demo(home, run), separators=(",", ":")))


if __name__ == "__main__":
    main()

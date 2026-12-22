"""Compact a documentation rebuild and rollback while preserving its audit trail."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(home, run):
    count = 128
    with tempfile.TemporaryDirectory(dir=home) as scratch:
        docs = Path(scratch) / "manual"
        docs.mkdir()
        capture = ("snapshot", "--root", f"manual={docs}", "--output")

        def render(revision, keep_correction=False):
            for i in range(count):
                page_revision = 2 if keep_correction and i == 42 else revision
                (docs / f"page-{i:03}.txt").write_bytes(f"Page {i}, revision {page_revision}\n".encode())

        render(1)
        (docs / "legacy.txt").write_bytes(b"Obsolete setup instructions\n")
        run(*capture, "base.pq")

        render(2)
        (docs / "legacy.txt").rename(docs.parent / "retired.txt")
        (docs / "preview.txt").write_bytes(b"Draft index\n")
        run(*capture, "preview.pq")

        # Keep the page 42 correction and the removal of the obsolete guide.
        render(1, keep_correction=True)
        (docs / "preview.txt").rename(docs.parent / "draft.txt")
        run(*capture, "final.pq")

    run("delta", "base.pq", "preview.pq", "--output", "build.delta")
    run("delta", "preview.pq", "final.pq", "--output", "rollback.delta")
    chain = ("base.pq", "build.delta", "rollback.delta")
    run("squash", *chain, "--stream-steps", "--output", "compact.delta")
    compact = (home / "compact.delta").read_bytes()
    if compact != run("squash", *chain) or compact != run("delta", "base.pq", "final.pq"):
        raise SystemExit("streamed squash differs from ordinary squash or the endpoint delta")
    header, *rows = map(json.loads, compact.splitlines())
    edits = [(r["path"], r["op"]) for r in rows]
    if header["changes"] != 2 or edits != [("legacy.txt", "drop"), ("page-042.txt", "put")]:
        raise SystemExit("expected only the retirement and the correction")
    if run("replay", "base.pq", "compact.delta") != (home / "final.pq").read_bytes():
        raise SystemExit("compact replay differs from the final inventory")

    # Keep both original steps to see the rolled-back work.
    history = json.loads(run("history", "base.pq", "--step", "build.delta",
                             "--step", "rollback.delta", "--summary"))
    fields = ("snapshots", "paths", "changes", "restored", "transient", "net_changes")
    if tuple(history[k] for k in fields) != (3, count + 2, 2 * count + 2, count - 1, 1, 2):
        raise SystemExit("history missed part of the rebuild or rollback")
    return dict(changes=history["changes"], restored=history["restored"],
                transient=history["transient"], retained=edits,
                original_bytes=sum((home / name).stat().st_size for name in chain[1:]),
                compact_bytes=len(compact), replay_matches=True)


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-stream-squash-") as tmp:
        home = Path(tmp).resolve()

        def run(*args):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode:
                raise SystemExit(f"{args[0]} failed with status {p.returncode} {p.stderr!r}")
            return p.stdout

        print(json.dumps(demo(home, run), separators=(",", ":")))


if __name__ == "__main__":
    main()

"""Review public documentation moves while retaining hidden duplicate evidence."""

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
                           capture_output=True, timeout=15)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p.stdout

    def saved(name, *args):
        path = home / name
        if run(*args, "--output", path, status=1) or path.lstat().st_mode != (stat.S_IFREG | 0o600):
            raise SystemExit("expected a private report and no standard output")
        return path.read_bytes()

    guide = b"Run setup once per workspace.\n"
    footer = b"Copyright notice\n"
    capture = ("--include", "**/*.txt")
    for side, folder, mode in (("before", "legacy", 0o640), ("after", "guide", 0o644)):
        docs = home / side
        public = docs / "public" / folder
        public.mkdir(parents=True)
        (docs / "internal").mkdir()
        (public / "setup.txt").write_bytes(guide)
        (public / "setup.txt").chmod(mode)
        (public / "footer.txt").write_bytes(footer)
        (docs / "internal/footer.txt").write_bytes(footer)
        for i in range(12):
            (docs / "public" / f"topic-{i:02}.txt").write_bytes(f"Topic {i}\n".encode())
        run("snapshot", "--root", f"docs={side}", *capture, "--output", side + ".pq")

    # Both copies of the footer count toward uniqueness even in a public-only review.
    view = ("--only", "public/**", "--moves", "--check")
    diff = ("diff", "before.pq", "after.pq", *view)
    report = saved("review.ndjson", *diff, "--chunk-entries", "2")
    if report != run(*diff, status=1):
        raise SystemExit("batched and ordinary move reports differ")
    rows = list(map(json.loads, report.splitlines()))
    events = [(r["path"], r["event"]) for r in rows]
    if events != [("public/guide/footer.txt", "added"), ("public/guide/setup.txt", "moved"),
                  ("public/legacy/footer.txt", "removed")]:
        raise SystemExit("the hidden footer copy must prevent an ambiguous move")

    # The guide kept its content, and its destination grants wider read access.
    move = rows[1]
    digest = hashlib.sha256(guide).hexdigest()
    if (move["from_path"], move["before"]["mode"], move["after"]["mode"]) != (
            "public/legacy/setup.txt", "0640", "0644"):
        raise SystemExit("the move lost its source path or permission change")
    if any(move[side]["sha256"] != digest for side in ("before", "after")):
        raise SystemExit("the moved guide changed content")
    moved = saved("moves.ndjson", *diff, "--chunk-entries", "1", "--event", "moved")
    if moved != report.splitlines(keepends=True)[1]:
        raise SystemExit("the filtered report should contain only the unique guide move")

    live = saved("live.ndjson", "compare", "--left", "docs=before", "--right", "docs=after",
                 *capture, *view, "--chunk-entries", "3")
    if live != report:
        raise SystemExit("the live comparison differs from the saved inventories")
    return dict(events=events, guide_mode=[move["before"]["mode"], move["after"]["mode"]],
                confirmed_moves=1, live_matches=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-external-moves-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

"""Gate a release folder while keeping a complete two-root inventory."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pathquill-selection-") as tmp:
        home = Path(tmp)
        app, scratch = home / "app", home / "scratch"
        release, archive = app / "release", app / "archive"
        for folder in (app, release, archive, scratch):
            folder.mkdir()
        roots = ["--root", f"app={app}", "--root", f"scratch={scratch}"]
        selection = ["--label", "app", "--only", "release/**"]

        def run(*args, code=0):
            proc = subprocess.run([cli, *args], capture_output=True, timeout=10, cwd=home)
            if proc.returncode != code or proc.stderr:
                raise SystemExit(f"{args} returned {proc.returncode} {proc.stderr!r}")
            return proc.stdout

        for name, content in (("index", "v1"), ("obsolete", "legacy")):
            (release / name).write_text(content, encoding="utf-8")
            (release / name).chmod(0o640)
        run("snapshot", *roots, "--output", "before")

        # Scratch activity alone leaves the selected check successful.
        (scratch / "temp").write_bytes(b"in progress")
        if run("check", "before", *roots, *selection):
            raise SystemExit("unselected scratch activity appeared in the release report")
        run("snapshot", *roots, "--output", "intermediate")

        # Archive one file and update another. Full comparison can pair
        # the move. The release folder sees a removal at the boundary.
        (release / "obsolete").rename(archive / "obsolete")
        (release / "index").write_bytes(b"v2")
        run("snapshot", *roots, "--output", "after")
        saved = run("diff", "--check", "--moves", *selection, "before", "after", code=1)
        live = run("check", "--moves", *selection, "before", *roots, code=1)
        if saved != live:
            raise SystemExit("saved and live selection disagree")
        actual = [(row["path"], row["event"]) for row in map(json.loads, saved.splitlines())]
        if actual != [("release/index", "modified"), ("release/obsolete", "removed")]:
            raise SystemExit(f"unexpected scoped events {actual!r}")
        timeline = run("history", *selection, "--summary", "before", "intermediate", "after")
        summary = json.loads(timeline)
        if summary["changes"] != 2 or summary["snapshots"] != 3:
            raise SystemExit("unexpected history totals")
        sys.stdout.buffer.write(saved + timeline)


if __name__ == "__main__":
    main()

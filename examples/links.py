"""Audit release shortcuts after the temporary working tree has disappeared."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-link-demo-") as project:
        home = Path(project)

        def invoke(*args, expected=0):
            result = subprocess.run([cli, *args], cwd=home, capture_output=True, timeout=12,
                                    stdin=subprocess.DEVNULL)
            if result.returncode != expected or result.stderr:
                raise SystemExit(f"{args}: status {result.returncode}, stderr {result.stderr!r}")
            return [json.loads(row) for row in result.stdout.split(b"\n") if row]

        with tempfile.TemporaryDirectory(dir=home) as tmp:
            tree = Path(tmp)
            releases = tree / "releases"
            releases.mkdir()
            (releases / "v2.txt").write_bytes(b"ready\n")
            (releases / "latest").symlink_to("v2.txt")
            (tree / "current").symlink_to("releases/latest")
            (tree / "old").symlink_to("releases/v1.txt")
            (tree / "draft").symlink_to("draft.txt")
            (tree / "draft.txt").write_bytes(b"work in progress\n")
            (tree / "a").symlink_to("b")
            (tree / "b").symlink_to("a")
            (tree / "outside").symlink_to("../outside")
            (tree / "fixed").symlink_to(releases / "v2.txt")
            (tree / "bad-slash").symlink_to("releases/v2.txt/")
            invoke("snapshot", "--root", f"release={tree}", "--exclude", "draft.txt",
                   "--output", "release.pq")

        # Even an absolute reference back into the former input tree stays
        # absolute. No binding or implicit working directory is available.
        summary, = invoke("links", "release.pq", "--summary", "--check", expected=1)
        if summary != dict(schema="pathquill.links.v1", root="release", links=9, resolved=2,
                           missing=1, unrecorded=1, absolute=1, escape=1, not_directory=1,
                           cycle=2, depth_limit=0):
            raise SystemExit(f"unexpected link summary: {summary!r}")
        current, = invoke("links", "release.pq", "--only", "current", "--check")
        if current != dict(schema="pathquill.link.v1", root="release", path="current",
                           target="releases/latest", status="resolved", hops=2,
                           resolved_path="releases/v2.txt", resolved_kind="file"):
            raise SystemExit(f"unexpected selection: {current!r}")
        for row in (current, summary):
            print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    main()

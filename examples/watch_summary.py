"""Report changed release notes and page text while checkpointing the whole build."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-summary-") as tmp:
        home = Path(tmp)
        docs, web, logs = (home / name for name in ("docs", "site", "logs"))
        for folder in (docs, web, logs):
            folder.mkdir()
        roots = ("--root", "web=site", "--root", "logs=logs", "--root", "docs=docs")

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=10)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p

        (docs / "guide.txt").write_bytes(b"Draft\n")
        (docs / "index.txt").write_bytes(b"Index\n")
        (web / "banner.txt").write_bytes(b"Testing\n")
        (web / "style.css").write_bytes(b"old\n")
        run("snapshot", *roots, "--output", "base.pq")

        # Resume after a release. The added note contributes four bytes to
        # docs. The logs label has only an addition, so it emits no row.
        (docs / "guide.txt").write_bytes(b"Published\n")
        (docs / "changes.txt").write_bytes(b"New\n")
        (logs / "build.txt").write_bytes(b"done\n")
        (web / "banner.txt").write_bytes(b"Live\n")
        (web / "style.css").write_bytes(b"updated\n")

        report = run("watch", *roots, "--from", "base.pq", "--checkpoint", "release.pq",
                     "--summary", "--only", "**/*.txt", "--event", "modified",
                     "--debounce-ms", "0", "--until-change", "--check", "--stats",
                     "--interval-ms", "10", "--scans", "3", status=1)
        if json.loads(report.stderr)["scan"] != 1:
            raise SystemExit("the resumed watch should stop on its first poll")

        expected = []
        for root, files, after, old, new in [("docs", 2, 3, 12, 20), ("web", 1, 1, 8, 5)]:
            row = dict(schema="pathquill.summary.v1", scan=1, root=root, changes=1, added=0,
                       removed=0, modified=1, replaced=0, moved=0, files_before=files,
                       files_after=after, bytes_before=old, bytes_after=new, bytes_delta=new - old)
            expected.append(json.dumps(row, separators=(",", ":")).encode() + b"\n")
        if report.stdout != b"".join(expected):
            raise SystemExit("unexpected release summary")
        if (home / "release.pq").read_bytes() != run("snapshot", *roots).stdout:
            raise SystemExit("the checkpoint missed a change outside the report")
        sys.stdout.buffer.write(report.stdout)


if __name__ == "__main__":
    main()

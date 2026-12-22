"""Reuse a donor snapshot's globs on unrelated bindings and saved reports."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-profiles-") as folder:
        home = Path(folder)
        with tempfile.TemporaryDirectory(dir=home) as original:
            donor = Path(original)
            (donor / "guide.md").write_text("version one", encoding="utf-8")
            subprocess.run([cli, "snapshot", "--root", f"old={donor}", "--include", "**/*.md",
                            "--exclude", "**/private", "--output", home / "donor"],
                           check=True, timeout=10)

        def run(*args):
            return subprocess.run([cli, *args], check=True, capture_output=True,
                                  stdin=subprocess.DEVNULL, cwd=home, timeout=10).stdout

        # No donor root or label is needed from here on.
        run("inspect", "--filters", "donor", "--output", "rules.json")
        profile = (home / "rules.json").read_bytes()
        if json.loads(profile) != {"schema": "pathquill.filters.v1",
                                   "include": ["**/*.md"], "exclude": ["**/private"]}:
            raise SystemExit("unexpected profile")
        for name in ("design/readme.md", "design/private/draft.md", "src/main.cc", "notes.md"):
            path = home / "current" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"new")
            path.chmod(0o640)
        roots = ("--root", "docs=current")
        from_file = run("snapshot", *roots, "--filters-from", "rules.json")
        if from_file != run("snapshot", *roots, "--filters-from", "donor"):
            raise SystemExit("snapshot and standalone filters disagree")
        run("snapshot", *roots, "--output", "all")
        report = run("inspect", "--filters-from", "rules.json", "all")
        paths = [json.loads(row)["path"] for row in report.splitlines()]
        if paths != ["design/readme.md", "notes.md"]:
            raise SystemExit("unexpected filtered report")
        sys.stdout.buffer.write(profile + report)


if __name__ == "__main__":
    main()

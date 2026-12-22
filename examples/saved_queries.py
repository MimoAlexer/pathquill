"""Save five private release reports and trace an unresolved link to a capture rule."""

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

    reports = home / "review"
    reports.mkdir()
    archive = home / "archive"
    archive.mkdir()
    base, release = archive / "base.pq", home / "release.pq"
    old, new = b"Welcome\n", b"Welcome to the release guide\n"
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        tree = Path(tmp)
        for folder in ("docs", "links", "drafts"):
            (tree / folder).mkdir()
        (tree / "drafts/notes.txt").write_bytes(b"Work in progress\n")
        (tree / "links/current").symlink_to("../docs/index.txt")
        (tree / "links/preview").symlink_to("../drafts/notes.txt")
        for data, target in ((old, base), (new, release)):
            (tree / "docs/index.txt").write_bytes(data)
            run("snapshot", "--root", f"site={tree}", "--exclude", "drafts", "--output", target)

    # The review uses only saved metadata after the generated build is gone.
    run("delta", base, release, "--output", archive / f"step-{5:020d}.delta")
    run("seal", "--recording", archive, "--output", "approved.seal")

    def save(command, *args, status=0):
        path = reports / f"{command}.ndjson"
        if run(command, *args, "--output", path, status=status):
            raise SystemExit(f"{command} also wrote to standard output")
        data = path.read_bytes()
        if path.lstat().st_mode != (stat.S_IFREG | 0o600) or data != run(command, *args, status=status):
            raise SystemExit(f"unexpected permissions or contents in {path.name}")
        return [json.loads(line) for line in data.splitlines()]

    receipt, = save("verify", "--recording", archive, "--expect-seal", "approved.seal")
    digest = json.loads(release.read_bytes().splitlines()[0])["sha256"]
    if not receipt["valid"] or (receipt["deltas"], receipt["entries"], receipt["target"]) != (1, 5, digest):
        raise SystemExit("the verified recording does not match the release")
    page, = save("inspect", release, "--kind", "file")
    if (page["path"], page["size"], page["sha256"]) != ("docs/index.txt", len(new), hashlib.sha256(new).hexdigest()):
        raise SystemExit("expected the published page only")
    growth, = save("growth", base, release, "--check", status=1)
    if (growth["path"], growth["bytes_delta"]) != ("docs", len(new) - len(old)):
        raise SystemExit("unexpected documentation growth")

    links = save("links", release, "--only", "links/**", "--check", status=1)
    if [(r["path"], r["status"], r["resolved_path"]) for r in links] != [
            ("links/current", "resolved", "docs/index.txt"), ("links/preview", "unrecorded", None)]:
        raise SystemExit("unexpected link resolution")
    rules = save("explain", "--filters-from", release, "--check",
                 "docs/index.txt", "drafts/notes.txt", status=1)
    if [(r["decision"], r["blocked_at"]) for r in rules] != [("selected", None), ("excluded", "drafts")]:
        raise SystemExit("expected the drafts rule to explain the unrecorded target")
    return dict(private_reports=5, release_verified=True, bytes_added=growth["bytes_delta"],
                review_link=links[1]["path"], blocked_by=rules[1]["exclude_pattern"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-saved-queries-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

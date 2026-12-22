"""Compare a backup and a working tree using small batches and private reports."""

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def demo(cli, home):
    old, new = "archive/manual.txt", "reference/manual.txt"
    index = "pages/index.txt"
    short, long = b"Chapters\n", b"Chapters and reference\n"
    manual = b"Field manual, third edition\n"
    pages = {f"pages/chapter-{i:02}.txt": f"Chapter {i}\n".encode() for i in range(32)}
    for side, name, title in (("backup", old, short), ("working", new, long)):
        for relative, data in {**pages, name: manual, index: title}.items():
            path = home / side / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o644)

    reports = home / "reports"
    reports.mkdir()
    files = len(pages) + 2
    before = sum(map(len, pages.values())) + len(manual) + len(short)
    after = before + len(long) - len(short)

    def save(name, batch, *options):
        target = reports / name
        command = [cli, "compare", "--left", "book=backup", "--right", "book=working",
                   "--include", "**/*.txt", "--jobs", "2", "--moves", "--stats", "--check",
                   "--chunk-entries", str(batch), "--output", target, *options]
        p = subprocess.run(command, cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=20)
        if p.returncode != 1 or p.stdout:
            raise SystemExit(f"expected saved changes and status 1, got {p.returncode} {p.stderr!r}")
        if target.lstat().st_mode != (stat.S_IFREG | 0o600):
            raise SystemExit("expected a private regular report")
        scans = [(r["scan"], r["files"], r["bytes_hashed"]) for r in map(json.loads, p.stderr.splitlines())]
        if scans != [(1, files, before), (2, files, after)]:
            raise SystemExit("unexpected backup or working scan totals")
        return target.read_bytes()

    # Each file starts in its own batch. The manual moves across the entire
    # sorted chapter list, so a match requires both complete inventories.
    edit, move = map(json.loads, save("changes.ndjson", 1).splitlines())
    if (edit["event"], edit["path"], edit["before"]["size"], edit["after"]["size"]) != (
            "modified", index, len(short), len(long)):
        raise SystemExit("expected an updated chapter index")
    if (move["event"], move["from_path"], move["path"]) != ("moved", old, new):
        raise SystemExit("expected one move across batches")
    if move["before"] != move["after"] or move["after"]["sha256"] != hashlib.sha256(manual).hexdigest():
        raise SystemExit("the manual contents should be unchanged")

    # Seven-entry batches leave a partial last batch. Only the index adds bytes.
    summary = json.loads(save("summary.ndjson", 7, "--summary"))
    if summary != dict(schema="pathquill.summary.v1", root="book", changes=2,
                       added=0, removed=0, modified=1, replaced=0, moved=1,
                       files_before=files, files_after=files, bytes_before=before,
                       bytes_after=after, bytes_delta=after - before):
        raise SystemExit("summary differs from the generated backup and working tree")
    return dict(files_per_side=files, moved_from=old, moved_to=new, modified=index,
                bytes_delta=summary["bytes_delta"], private_reports=2)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-compare-chunks-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

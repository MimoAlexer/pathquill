"""Locate retired logos across renamed release assets and verify the replacement."""

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args, status=0):
        result = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=10)
        if result.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {result.returncode} {result.stderr!r}")
        return result.stdout

    def digest(data):
        return hashlib.sha256(data).hexdigest()

    circle = b'<svg><circle r="9"/></svg>\n'
    square = b'<svg><rect width="9" height="9"/></svg>\n'
    updated = b'<svg><circle r="8"/></svg>\n'
    retired = [("desktop", "icons/brand.svg", circle),
               ("mobile", "static/hero.svg", circle),
               ("mobile", "static/menu.svg", square)]
    for root, name, data in retired:
        path = home / root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # Both builds also share a larger asset that should stay out of the report.
    for root in ("desktop", "mobile"):
        (home / root / "background.svg").write_bytes(b"<svg>" + b" " * 100 + b"</svg>")
    roots = ("--root", "mobile=mobile", "--root", "desktop=desktop")
    run("snapshot", *roots, "--output", "before.pq")

    # Supply the known content digests even when the original filenames are unknown.
    query = ("--sha256", digest(circle).upper(), "--sha256", digest(square), "--check")
    found = run("inspect", "before.pq", *query, status=1)
    rows = list(map(json.loads, found.splitlines()))
    matches = [(r["root"], r["path"], r["sha256"]) for r in rows]
    if matches != [(root, name, digest(data)) for root, name, data in retired]:
        raise SystemExit("expected all three retired assets across both builds")
    top = json.loads(run("inspect", "before.pq", *query, "--largest", "1", status=1))
    if top != rows[2]:
        raise SystemExit("the square logo should be the largest matching asset")

    # Only the circle appears twice. A duplicate audit alone would miss the square.
    report = home / "copies.ndjson"
    if run("duplicates", "before.pq", *query, "--chunk-entries", "1", "--output", report, status=1):
        raise SystemExit("the private duplicate report should leave standard output empty")
    copies = list(map(json.loads, report.read_bytes().splitlines()))
    expected = [dict(schema="pathquill.duplicate.v1", root=root, path=name, size=len(data),
                     sha256=digest(data), copies=2) for root, name, data in retired[:2]]
    if report.lstat().st_mode != (stat.S_IFREG | 0o600) or copies != expected:
        raise SystemExit("unexpected duplicate report or permissions")

    # Update only the three generated fixtures, then capture a fresh inventory.
    for root, name, _ in retired:
        (home / root / name).write_bytes(updated)
    run("snapshot", *roots, "--output", "after.pq")
    if run("inspect", "after.pq", *query) or run("duplicates", "after.pq", *query):
        raise SystemExit("a retired logo remains")
    summary = run("inspect", "after.pq", *query, "--summary")
    remaining = [(r["root"], r["entries"], r["bytes"]) for r in map(json.loads, summary.splitlines())]
    if remaining != [("desktop", 0, 0), ("mobile", 0, 0)]:
        raise SystemExit("expected zero remaining matches in each build")
    return dict(retired_paths=[f"{root}/{name}" for root, name, _ in matches],
                duplicate_paths=len(copies), remaining_by_build={root: n for root, n, _ in remaining})


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-digest-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

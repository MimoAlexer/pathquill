"""Audit duplicate assets and license notices in two generated release bundles."""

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

    notice = b"Example Studio asset license\n"
    logo = b'<svg width="8" height="8"></svg>\n'
    for i, label in enumerate(("desktop", "mobile")):
        root = home / label
        bundle = root / "bundle"
        (bundle / "assets").mkdir(parents=True)
        (bundle / "items").mkdir()
        (bundle / "LICENSE.txt").write_bytes(notice)
        (bundle / "assets/logo.svg").write_bytes(logo)
        (bundle / "assets/logo.svg").chmod(0o640 if i else 0o644)
        for j in range(6):
            (bundle / f"items/{j}.txt").write_bytes(f"slot-{6*i+j:03}".encode())
        (root / "source-license.txt").write_bytes(notice)
        (bundle / "current.txt").symlink_to("LICENSE.txt")
        (bundle / "version").write_bytes(b"v1")
        (bundle / "cache.bin").write_bytes(b"x" * 65)
    vendor = home / "desktop/bundle/vendor"
    vendor.mkdir()
    (vendor / "LICENSE.txt").write_bytes(notice)
    run("snapshot", "--root", "mobile=mobile", "--root", "desktop=desktop", "--output", "release.pq")

    # Scope the audit to bundled regular files, including the twelve distinct 8-byte items.
    audit = ("duplicates", "release.pq", "--only", "bundle/**", "--min-bytes", "8", "--max-bytes", "64")

    def line(row):
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    def member(root, name, data, copies):
        return line(dict(schema="pathquill.duplicate.v1", root=root, path="bundle/" + name,
                         size=len(data), sha256=hashlib.sha256(data).hexdigest(), copies=copies))

    # Output follows the original label and path order, even for interleaved groups.
    expected = (member("desktop", "LICENSE.txt", notice, 3) + member("desktop", "assets/logo.svg", logo, 2)
                + member("desktop", "vendor/LICENSE.txt", notice, 3) + member("mobile", "LICENSE.txt", notice, 3)
                + member("mobile", "assets/logo.svg", logo, 2))
    summary = dict(schema="pathquill.duplicates.v1", files=17, bytes=12*8 + 3*len(notice) + 2*len(logo),
                   groups=2, duplicate_paths=5, extra_paths=3, extra_bytes=2*len(notice) + len(logo))
    for name, options, wanted in (("members", (), expected), ("totals", ("--summary",), line(summary))):
        if run(*audit, *options) != wanted:
            raise SystemExit(f"unexpected ordinary {name} report")
        for batch in (None, 2):
            target = home / f"{name}-{batch or 'ordinary'}.ndjson"
            extra = ("--chunk-entries", str(batch)) if batch else ()
            if run(*audit, *options, *extra, "--check", "--output", target, status=1):
                raise SystemExit("saved reports should leave standard output empty")
            if target.lstat().st_mode != (stat.S_IFREG | 0o600) or target.read_bytes() != wanted:
                raise SystemExit(f"unexpected permissions or contents in {target.name}")
    return summary


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-external-duplicates-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

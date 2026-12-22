"""Find the biggest build output and the folder responsible for the latest increase."""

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

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        for snapshot, symbols in (("before.pq", 4), ("after.pq", 28)):
            tree = Path(tmp) / snapshot
            for folder in ("aliases", "assets/icons", "bin", "symbols"):
                (tree / folder).mkdir(parents=True)
            (tree / "VERSION").write_bytes(b"v2\n")
            (tree / "assets/background.pack").write_bytes(b"a" * (48 * 1024))
            (tree / "assets/icons/ui.pack").write_bytes(b"b" * (16 * 1024))
            (tree / "bin/app").write_bytes(b"c" * (8 * 1024))
            (tree / "symbols/app.debug").write_bytes(b"d" * (symbols * 1024))
            (tree / "aliases/current").symlink_to("../bin/app")
            run("snapshot", "--root", f"app={tree}", "--output", snapshot)

    def bucket(path, size, files=0, dirs=0, links=0, depth=1):
        return dict(schema="pathquill.footprint.v1", root="app", path=path, depth=depth,
                    entries=files + dirs + links, files=files, dirs=dirs, symlinks=links,
                    fifos=0, sockets=0, blocks=0, chars=0, bytes=size)

    # The root owns its four directory entries. The alias contributes no file bytes.
    root = bucket(".", 3, files=1, dirs=4)
    aliases = bucket("aliases", 0, links=1)
    assets = bucket("assets", 64 * 1024, files=2, dirs=1)
    binary = bucket("bin", 8 * 1024, files=1)
    symbols = bucket("symbols", 28 * 1024, files=1)
    inspect = ("inspect", "after.pq", "--summary", "--check")

    def audit(name, expected, *extra):
        args = (*inspect, "--depth", "1", *extra)
        wanted = b"".join(json.dumps(row, separators=(",", ":")).encode() + b"\n" for row in expected)
        if run(*args, status=1) != wanted:
            raise SystemExit(f"unexpected {name} footprint")
        saved = home / f"{name}.ndjson"
        if run(*args, "--chunk-entries", "1", "--output", saved, status=1):
            raise SystemExit("saved footprint also wrote to standard output")
        if saved.lstat().st_mode != (stat.S_IFREG | 0o600) or saved.read_bytes() != wanted:
            raise SystemExit(f"unexpected private {name} report")

    audit("all", [root, aliases, assets, binary, symbols])
    audit("largest", [assets, symbols], "--largest", "2")
    audit("links", [aliases], "--kind", "symlink", "--largest", "1")
    total = json.loads(run(*inspect, "--depth", "0", status=1))
    if total != bucket(".", 100 * 1024 + 3, files=5, dirs=5, links=1, depth=0):
        raise SystemExit("expected every directory, file and link to count once")

    growth = json.loads(run("growth", "before.pq", "after.pq", "--depth", "1", "--check", status=1))
    if (growth["path"], growth["bytes_delta"], growth["bytes_after"]) != ("symbols", 24 * 1024, symbols["bytes"]):
        raise SystemExit("expected only the debug symbols to grow")
    return dict(largest_folder=assets["path"], largest_bytes=assets["bytes"],
                growing_folder=growth["path"], added_bytes=growth["bytes_delta"],
                entries=total["entries"], logical_bytes=total["bytes"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-footprint-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

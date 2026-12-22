"""Find a deployment that switched its public alias before the new file arrived."""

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

    archive = home / "record"
    archive.mkdir()
    versions = {"v1.txt": b"First release\n", "v2.txt": b"Second release\n"}
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        previous = None
        for scan in (0, 4, 9):
            tree = Path(tmp) / str(scan)
            for folder in ("public", "channels", "releases"):
                (tree / folder).mkdir(parents=True)
            (tree / "public/current").symlink_to("../channels/stable")
            (tree / "channels/stable").symlink_to("../releases/v2.txt" if scan else "../releases/v1.txt")
            for name, data in versions.items():
                if name == "v2.txt" and scan < 9:
                    continue
                path = tree / "releases" / name
                path.write_bytes(data)
                path.chmod(0o644)
            snapshot = tree.parent / f"{scan}.pq" if scan else archive / "base.pq"
            run("snapshot", "--root", f"app={tree}", "--output", snapshot)
            if previous:
                run("delta", previous, snapshot, "--output", archive / f"step-{scan:020d}.delta")
            previous = snapshot

    # Only the recording remains. Each reference covers the exact prefix under review.
    def review(scan, status, present):
        source = ("--recording", archive, "--through-scan", str(scan))
        seal = home / f"scan-{scan}.seal"
        run("seal", *source, "--output", seal)

        def query(command, args, expected, code=0):
            target = home / f"{command}-{scan}.ndjson"
            flags = (command, *source, "--expect-seal", seal, *args)
            data = b"".join(json.dumps(r, separators=(",", ":")).encode() + b"\n" for r in expected)
            if run(*flags, status=code) != data:
                raise SystemExit(f"unexpected {command} results at scan {scan}")
            if run(*flags, "--stream-steps", "--output", target, status=code):
                raise SystemExit("saved queries should leave standard output empty")
            if target.lstat().st_mode != (stat.S_IFREG | 0o600) or target.read_bytes() != data:
                raise SystemExit(f"unexpected contents or permissions for {target.name}")

        entries = [dict(schema="pathquill.entry.v1", root="app", path="releases/" + name,
                        kind="file", mode="0644", size=len(versions[name]),
                        sha256=hashlib.sha256(versions[name]).hexdigest()) for name in present]
        query("inspect", ("--only", "releases/**", "--kind", "file"), entries)

        chain = [("public/current", "../channels/stable"), ("channels/stable", "../releases/v2.txt")]
        trace = [dict(schema="pathquill.link-step.v1", root="app", path="public/current",
                      hop=i, link=link, target=target) for i, (link, target) in enumerate(chain, 1)]
        fixed = status == "resolved"
        trace.append(dict(schema="pathquill.link.v1", root="app", path="public/current",
                          target=chain[0][1], status=status, hops=2,
                          resolved_path="releases/v2.txt" if fixed else None,
                          resolved_kind="file" if fixed else None))
        query("links", ("--only", "public/current", "--status", status, "--trace", "--check"),
              trace, code=0 if fixed else 1)
        return dict(scan=scan, releases=present, alias=status, target=chain[-1][1])

    return [review(4, "missing", ["v1.txt"]), review(9, "resolved", ["v1.txt", "v2.txt"])]


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-recorded-queries-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

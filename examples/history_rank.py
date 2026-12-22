"""Find repeatedly reverted release settings that disappear from an endpoint diff."""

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

    # Six builds. The ID advances every time. Three settings flip back and forth.
    values = {
        ("web", "build-id.txt"): ["100", "101", "102", "103", "104", "105"],
        ("api", "flags.cfg"): ["off", "on", "off", "on", "off", "off"],
        ("api", "routes.cfg"): ["v1", "v1", "v2", "v1", "v2", "v1"],
        ("web", "banner.txt"): ["Live", "Test", "Live", "Live", "Test", "Live"],
    }
    saved, steps = [], []
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        tree = Path(tmp)
        for label in ("api", "web"):
            (tree / label).mkdir()
        for i in range(6):
            for (label, name), versions in values.items():
                path = tree / label / name
                path.write_bytes(versions[i].encode())
                path.chmod(0o644)
            snapshot = f"{i}.pq"
            run("snapshot", "--root", f"web={tree / 'web'}", "--root", f"api={tree / 'api'}",
                "--output", snapshot)
            if saved:
                run("delta", saved[-1], snapshot, "--output", f"{i}.delta")
                steps.extend(("--step", f"{i}.delta"))
            saved.append(snapshot)

    endpoint = json.loads(run("diff", saved[0], saved[-1], "--check", status=1))
    if (endpoint["root"], endpoint["path"]) != ("web", "build-id.txt"):
        raise SystemExit("only the build ID should differ at the endpoints")

    def row(label, name, first, last, changes, net="restored"):
        def metadata(text):
            data = text.encode()
            return dict(kind="file", mode="0644", size=len(data), sha256=hashlib.sha256(data).hexdigest())

        versions = values[label, name]
        entry = dict(schema="pathquill.history.v1", root=label, path=name, first_step=first,
                     last_step=last, changes=changes, added=0, removed=0, modified=changes,
                     replaced=0, net=net, before=metadata(versions[0]), after=metadata(versions[-1]))
        return json.dumps(entry, separators=(",", ":")).encode() + b"\n"

    build = row("web", "build-id.txt", 1, 5, 5, "modified")
    flags = row("api", "flags.cfg", 1, 4, 4)
    routes = row("api", "routes.cfg", 2, 5, 4)
    banner = row("web", "banner.txt", 1, 5, 4)
    rank = ("history", "--most-changed", "3", "--check")
    if run(*rank, *saved, status=1) != build + flags + routes:
        raise SystemExit("expected the build ID and both API settings at the tie cutoff")

    # Rank restored paths only. This brings the equally active web banner into view.
    review = (*rank, "--net", "restored", "--min-changes", "4", saved[0], *steps, "--stream-steps")
    visible = run(*review, status=1)
    if visible != flags + routes + banner:
        raise SystemExit("expected all three restored settings, ordered by root and path")
    audit = home / "review.ndjson"
    if run(*review, "--chunk-entries", "1", "--output", audit, status=1):
        raise SystemExit("the saved report should leave standard output empty")
    if audit.lstat().st_mode != (stat.S_IFREG | 0o600) or audit.read_bytes() != visible:
        raise SystemExit("the private batched ranking differs from the streamed results")
    return dict(endpoint_change=endpoint["path"],
                review=[(r["root"], r["path"], r["changes"]) for r in map(json.loads, visible.splitlines())])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-rank-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

"""Find a release alias loop behind a public shortcut and check a repaired build."""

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

    def capture(name, candidate):
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            tree = Path(tmp)
            for folder in ("public", "aliases", "releases"):
                (tree / folder).mkdir()
            (tree / "releases/v2.txt").write_bytes(b"Release 2\n")
            (tree / "public/current").symlink_to("../aliases/stable")
            (tree / "public/help").symlink_to("../releases/v2.txt")
            (tree / "aliases/stable").symlink_to("candidate")
            (tree / "aliases/candidate").symlink_to(candidate)
            run("snapshot", "--root", f"app={tree}", "--output", name + ".pq")

    def trace(name, source, *filters, status=0):
        args = ("links", name + ".pq", "--only", source, "--trace", "--check", *filters)
        path = home / (name + ".ndjson")
        if run(*args, "--output", path, status=status):
            raise SystemExit("a saved trace should leave standard output empty")
        data = path.read_bytes()
        if path.lstat().st_mode != (stat.S_IFREG | 0o600) or data != run(*args, status=status):
            raise SystemExit("the private trace differs from the displayed report")
        *steps, result = map(json.loads, data.splitlines())
        if result["hops"] != len(steps) or result["path"] != "public/current":
            raise SystemExit("unexpected source or expansion count")
        return steps, result

    def expansions(target):
        chain = [("public/current", "../aliases/stable"), ("aliases/stable", "candidate"),
                 ("aliases/candidate", target)]
        return [dict(schema="pathquill.link-step.v1", root="app", path="public/current",
                     hop=i, link=link, target=value) for i, (link, value) in enumerate(chain, 1)]

    capture("broken", "stable")
    # Only public links are in scope. The trace still includes both internal aliases.
    steps, issue = trace("broken", "public/**", "--status", "missing", "--status", "cycle", status=1)
    if steps != expansions("stable") or issue["status"] != "cycle":
        raise SystemExit("expected the candidate to lead back to the active stable alias")
    ok = json.loads(run("links", "broken.pq", "--only", "public/**", "--status", "resolved", "--check"))
    if ok["path"] != "public/help":
        raise SystemExit("the resolved-only check should pass for the help shortcut")

    # Rebuild with the candidate pointing directly to the release, then audit again.
    capture("repaired", "../releases/v2.txt")
    fixed, result = trace("repaired", "public/current", "--status", "resolved")
    if fixed != expansions("../releases/v2.txt") or result["resolved_path"] != "releases/v2.txt":
        raise SystemExit("the corrected shortcut did not reach release 2")
    remaining = json.loads(run("links", "repaired.pq", "--status", "unresolved", "--summary", "--check"))
    if remaining["root"] != "app" or remaining["links"] != 0:
        raise SystemExit("expected a quiet summary for the repaired release")
    return dict(source=issue["path"], cycle=[[s["link"], s["target"]] for s in steps],
                repaired_target=result["resolved_path"], unresolved=remaining["links"])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-link-trace-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

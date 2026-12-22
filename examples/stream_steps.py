"""Verify and replay two full rebuilds, then save one live fix as a third step."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(home, run):
    tree = home / "build"
    tree.mkdir()
    roots = ("--root", "bundle=build")
    capture = ("snapshot", *roots, "--include", "**/*.txt")
    count = 128

    def rebuild(version, snapshot):
        for i in range(count):
            (tree / f"module-{i:03}.txt").write_bytes(f"module {i}, release {version}\n".encode())
        run(*capture, "--output", snapshot)

    def header(path):
        with (home / path).open("rb") as stream:
            return json.loads(stream.readline())

    # Every module changes twice. A preview appears only in the middle release.
    rebuild(1, "base.pq")
    with tempfile.TemporaryDirectory(dir=home) as scratch:
        middle = Path(scratch) / "preview.pq"
        preview = tree / "preview.txt"
        preview.write_bytes(b"release candidate\n")
        rebuild(2, middle)
        run("delta", "base.pq", middle, "--output", "preview.delta")
        preview.rename(tree / "preview.bak")
        rebuild(3, "release.pq")
        run("delta", middle, "release.pq", "--output", "release.delta")

    chain = ("base.pq", "preview.delta", "release.delta")
    changes = [header(step)["changes"] for step in chain[1:]]
    receipt = json.loads(run("verify", *chain, "--stream-steps"))
    if changes != [count + 1, count + 1] or receipt != dict(
            schema="pathquill.chain.v1", valid=True, deltas=2, entries=count,
            base=header("base.pq")["sha256"], target=header("release.pq")["sha256"]):
        raise SystemExit("unexpected rebuild counts or chain receipt")
    run("replay", *chain, "--output", "rebuilt.pq", "--stream-steps")
    if (home / "rebuilt.pq").read_bytes() != (home / "release.pq").read_bytes():
        raise SystemExit("streamed replay differs from the saved release")

    # Check the build against the same chain and append just the new edit.
    fix = "module-042.txt"
    (tree / fix).write_bytes(b"module 42, hotfix\n")
    event = json.loads(run("check", "base.pq", "--step", "preview.delta",
                           "--step", "release.delta", *roots, "--chunk-entries", "17",
                           "--delta-output", "fix.delta", "--stream-steps", status=1))
    if (event["root"], event["path"], event["event"]) != ("bundle", fix, "modified"):
        raise SystemExit("expected only the hotfix")
    run("replay", *chain, "fix.delta", "--output", "latest.pq", "--stream-steps")
    if header("fix.delta")["changes"] != 1 or (home / "latest.pq").read_bytes() != run(*capture):
        raise SystemExit("the extended chain differs from a fresh capture")
    return dict(modules=count, rebuild_changes=changes, release_matches=True,
                hotfix=fix, final_steps=3, fresh_capture_matches=True)


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-stream-steps-") as tmp:
        home = Path(tmp).resolve()

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p.stdout

        print(json.dumps(demo(home, run), separators=(",", ":")))


if __name__ == "__main__":
    main()

"""Advance a build inventory with chunked checks while reporting public edits only."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(home, run):
    tree = home / "build"
    for name in ("public", "internal", "objects"):
        (tree / name).mkdir(parents=True)
    page = tree / "public/index.txt"
    guide = tree / "public/guide.txt"
    version = tree / "internal/version.txt"
    log = tree / "internal/build.txt"
    page.write_bytes(b"draft\n")
    guide.write_bytes(b"installation guide\n")
    version.write_bytes(b"version 1\n")
    log.write_bytes(b"started\n")
    for i in range(60):
        (tree / f"objects/{i:02}.txt").write_bytes(f"object {i}\n".encode())

    roots = ("--root", "app=build")
    capture = ("snapshot", *roots, "--include", "**/*.txt")
    check = ("check", "base.pq", *roots, "--chunk-entries", "7", "--jobs", "3")
    report = ("--only", "public/**", "--moves")
    run(*capture, "--output", "base.pq")

    # An internal edit advances the chain even though the public report is empty.
    version.write_bytes(b"version 2\n")
    if run(*check, *report, "--delta-output", "first.delta"):
        raise SystemExit("an internal edit reached the public report")
    run(*capture, "--output", "middle.pq")
    if run("replay", "base.pq", "first.delta") != (home / "middle.pq").read_bytes():
        raise SystemExit("the first delta lost the unreported version change")

    page.write_bytes(b"published\n")
    guide.rename(tree / "public/manual.txt")
    log.write_bytes(b"finished\n")
    steps = ("--step", "first.delta")
    live = run(*check, *steps, *report, "--delta-output", "next.delta", status=1)

    # Independent reference captures are needed only for this comparison.
    run(*capture, "--output", "current.pq")
    offline = run("diff", "middle.pq", "current.pq", *report, "--check", status=1)
    events = [(r["path"], r["event"]) for r in map(json.loads, live.splitlines())]
    if live != offline or events != [("public/index.txt", "modified"), ("public/manual.txt", "moved")]:
        raise SystemExit("the public report differs from the expected saved comparison")
    delta = (home / "next.delta").read_bytes()
    if delta != run("delta", "middle.pq", "current.pq"):
        raise SystemExit("the new delta must cover every change since the first step")
    changes = json.loads(delta.split(b"\n", 1)[0])["changes"]
    if changes != 4:
        raise SystemExit("expected the edit, both rename paths and the hidden build log")

    if run(*check, *steps, "--step", "next.delta", "--checkpoint", "verified.pq"):
        raise SystemExit("the complete chain repeated a settled change")
    if (home / "verified.pq").read_bytes() != (home / "current.pq").read_bytes():
        raise SystemExit("checkpoint differs from a fresh capture")
    return dict(files=64, chunk_entries=7, first_report_events=0, public_events=events,
                next_delta_changes=changes, report_matches=True, delta_matches=True,
                checkpoint_matches=True)


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-chunk-live-") as tmp:
        home = Path(tmp)

        def run(*args, status=0):
            p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=15)
            if p.returncode != status:
                raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
            return p.stdout

        print(json.dumps(demo(home, run), separators=(",", ":")))


if __name__ == "__main__":
    main()

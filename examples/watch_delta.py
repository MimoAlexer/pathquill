"""Report one public build edit and preserve both edits in a verified watch delta."""

import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


PAGE = "public/index.html"
STATE = ".build/state.json"
FILTERS = ("--include", "**/*.html", "--include", "**/*.json", "--include", "**/*.o")


def demo(home, run):
    # Keep all saved metadata outside the generated build.
    with tempfile.TemporaryDirectory(prefix="build-", dir=home) as tmp:
        tree = Path(tmp)
        for folder in ("public", ".build", "obj"):
            (tree / folder).mkdir()
        page, state = tree / PAGE, tree / STATE
        page.write_bytes(b"<h1>Build 1</h1>\n")
        state.write_bytes(b'{"build":1}\n')
        for i in range(254):
            item = tree / f"obj/module-{i:03}.o"
            item.write_bytes(f"module {i:03}\n".encode())
            item.chmod(0o644)
        page.chmod(0o644)
        state.chmod(0o600)

        root = ("--root", f"build={tree}")
        run("snapshot", *root, *FILTERS, "--output", "base.pq")
        page.write_bytes(b"<h1>Build 2</h1>\n")
        state.write_bytes(b'{"build":2}\n')

        # Compare one settled observation after downtime. Only the public edit
        # appears in the report. The original capture filters still cover both.
        report = run("watch", *root, "--from", "base.pq", "--delta-output", "step.delta",
                     "--scans", "1", "--debounce-ms", "0", "--only", "public/**")
        event = json.loads(report)
        if (event["scan"], event["root"], event["path"], event["event"]) != (
                1, "build", PAGE, "modified"):
            raise SystemExit("expected one public edit on the first poll")
        fresh = run("snapshot", *root, *FILTERS)

    # The build tree is gone. Verify and reconstruct its inventory offline.
    step = home / "step.delta"
    mode = step.lstat().st_mode
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
        raise SystemExit("expected a private mode 0600 delta")
    header, *edits = [json.loads(row) for row in step.read_bytes().splitlines()]
    paths = [edit["path"] for edit in edits]
    if (header["changes"] != 2 or paths != [STATE, PAGE]
            or any(edit["root"] != "build" or edit["op"] != "put" for edit in edits)):
        raise SystemExit("the delta must include both the internal and public edits")
    receipt = json.loads(run("verify", "base.pq", "step.delta"))
    target = json.loads(fresh.split(b"\n", 1)[0])["sha256"]
    if (receipt["schema"] != "pathquill.chain.v1" or receipt["valid"] is not True
            or receipt["deltas"] != 1 or receipt["entries"] != 256
            or receipt["base"] != header["base"] or receipt["target"] != target):
        raise SystemExit("chain verification did not confirm the complete build")
    if run("replay", "base.pq", "step.delta") != fresh:
        raise SystemExit("replayed metadata differs from the fresh snapshot")

    # Both histories keep the baseline. Compare the space used by the next step.
    size = step.stat().st_size
    if size >= len(fresh):
        raise SystemExit("expected the sparse delta to be smaller than a full snapshot")
    return dict(files=receipt["entries"], reported=[event["path"]], recorded=paths,
                next_snapshot_bytes=len(fresh), delta_bytes=size, saved_bytes=len(fresh) - size,
                replay_matches=True)


def main():
    cli = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-delta-") as tmp:
        home = Path(tmp).resolve()

        def run(*args):
            result = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15)
            if result.returncode:
                raise SystemExit(result.stderr.decode("utf-8", errors="replace").strip()
                                 or f"{args[0]} exited with {result.returncode}")
            return result.stdout

        print(json.dumps(demo(home, run), separators=(",", ":")))


if __name__ == "__main__":
    main()

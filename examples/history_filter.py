"""Find repeated build churn while ignoring short-lived files and ordinary edits."""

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

    def line(row):
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    flags = (b"safe", b"fast", b"trace", b"trace", b"safe", b"safe")
    work = (None, None, b"1", b"1", b"12", None)
    saved, steps = [], []
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        for i, (mode, progress) in enumerate(zip(flags, work)):
            build, docs = (Path(tmp) / str(i) / root for root in ("build", "docs"))
            build.mkdir(parents=True)
            docs.mkdir()
            (build / "flags.txt").write_bytes(mode)
            (build / "flags.txt").chmod(0o644)
            if progress:
                (build / "work.tmp").write_bytes(progress)
            if i == 1:
                (build / "brief.tmp").write_bytes(b"short")
            (docs / "release.txt").write_bytes(f"Draft {i}\n".encode())
            name = f"{i}.pq"
            run("snapshot", "--root", f"docs={docs}", "--root", f"build={build}", "--output", name)
            if saved:
                run("delta", saved[-1], name, "--output", f"{i}.delta")
                steps.extend(("--step", f"{i}.delta"))
            saved.append(name)

    # The brief file changed only twice. The release notes changed five times and stayed changed.
    churn = ("history", "--net", "restored", "--net", "transient", "--check")
    filters = (*churn, "--min-changes", "3")
    stable = dict(kind="file", mode="0644", size=4, sha256=hashlib.sha256(b"safe").hexdigest())
    expected = line(dict(schema="pathquill.history.v1", root="build", path="flags.txt",
                         first_step=1, last_step=4, changes=3, added=0, removed=0, modified=3,
                         replaced=0, net="restored", before=stable, after=stable))
    expected += line(dict(schema="pathquill.history.v1", root="build", path="work.tmp",
                          first_step=2, last_step=5, changes=3, added=1, removed=1, modified=1,
                          replaced=0, net="transient", before=None, after=None))
    if run(*filters, *saved, status=1) != expected:
        raise SystemExit("expected just the reverted flags and the repeated work file")
    if run(*churn, "--min-changes", "4", *saved):
        raise SystemExit("neither path changed four times")

    chain = (*filters, saved[0], *steps, "--stream-steps")
    report = home / "churn.ndjson"
    if run(*chain, "--output", report, status=1):
        raise SystemExit("a saved report should leave standard output empty")
    if report.lstat().st_mode != (stat.S_IFREG | 0o600) or report.read_bytes() != expected:
        raise SystemExit("the private delta history differs from the expected audit")

    # Include every transition of each qualifying path, even the first two.
    rows = list(map(json.loads, run(*chain, "--by-step", status=1).splitlines()))
    actual = [(r["step"], r["root"], r["changes"], r["files_delta"], r["bytes_delta"]) for r in rows]
    wanted = []
    for i, (changes, files, size) in enumerate([(1, 0, 0), (2, 1, 2), (0, 0, 0), (2, 0, 0), (1, -1, -2)], 1):
        wanted.extend([(i, "build", changes, files, size), (i, "docs", 0, 0, 0)])
    if actual != wanted:
        raise SystemExit("filtered history lost an early change or a quiet step")
    return dict(investigate=["build/flags.txt", "build/work.tmp"], matched_changes=6,
                active_steps=[r["step"] for r in rows if r["changes"]])


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-history-filter-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

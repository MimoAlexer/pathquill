"""Guard a watch against bulk removals and review the changes before checkpointing."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demo(cli, home):
    def run(*args, status=0):
        p = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        if p.returncode != status:
            raise SystemExit(f"{args[0]} expected status {status}, got {p.returncode} {p.stderr!r}")
        return p

    # Model an incomplete build in a separate tree. No original files are removed.
    for name in ("previous", "incoming"):
        site = home / name
        site.mkdir()
        (site / "index.html").write_bytes(b"Home")
        (site / "build.id").write_bytes(name.encode())
    for page in ("about.html", "help.html"):
        (home / "previous" / page).write_bytes(b"Page")
    for i in range(6):
        (home / "previous" / f"locale-{i}.txt").write_bytes(b"Translation")

    base = home / "previous.pq"
    run("snapshot", "--root", "site=previous", "--output", base)
    baseline = base.read_bytes()
    roots = ("--root", "site=incoming")
    watch = ("watch", *roots, "--from", base, "--only", "**/*.html", "--event", "removed", "--check")

    def blocked(option, debounce, *save):
        p = run(*watch, "--scans", "1", "--debounce-ms", debounce, option, "8", *save, status=2)
        if p.stdout or option.encode() not in p.stderr:
            raise SystemExit(f"expected the whole poll to be refused by {option}")

    # The report would show two removals. The guard also counts six missing translations
    # and the changed build ID, whether the nine paths are settled or still pending.
    record = home / "incident"
    record.mkdir()
    blocked("--limit-settled", "0", "--record-steps", record)
    if list(record.iterdir()) != [record / "base.pq"] or (record / "base.pq").read_bytes() != baseline:
        raise SystemExit("the refused poll should leave just the original recording baseline")
    for option, delay in (("--limit-settled", "0"), ("--limit-pending", "60000")):
        blocked(option, delay, "--checkpoint", "rejected.pq")
        if (home / "rejected.pq").exists():
            raise SystemExit("the failed poll published a checkpoint")

    # Inspect the entire change set before accepting a new baseline.
    summary = json.loads(run("check", base, *roots, "--summary", status=1).stdout)
    if (summary["changes"], summary["removed"], summary["modified"]) != (9, 8, 1):
        raise SystemExit("expected eight removals and a new build ID")

    # At the exact limit a poll is allowed. A pending-only poll publishes no edits.
    if run(*watch, "--limit-pending", "9", "--limit-settled", "0",
           "--debounce-ms", "60000", "--scans", "1").stdout:
        raise SystemExit("unexpected edits during the quiet period")
    reviewed = home / "reviewed.pq"
    p = run(*watch, "--limit-settled", "9", "--limit-pending", "0", "--debounce-ms", "0",
            "--max-events", "1", "--scans", "2", "--interval-ms", "10", "--stats",
            "--checkpoint", reviewed, status=1)
    events = [(r["path"], r["event"]) for r in map(json.loads, p.stdout.splitlines())]
    if json.loads(p.stderr)["scan"] != 1 or events != [("about.html", "removed"), ("help.html", "removed")]:
        raise SystemExit("the graceful event threshold should preserve both removals in scan one")
    if run("check", reviewed, *roots).stdout or base.read_bytes() != baseline:
        raise SystemExit("the new baseline is incomplete or the original changed")
    return dict(reviewed_changes=summary["changes"], visible_removals=[name for name, _ in events],
                hidden_changes=summary["changes"] - len(events), original_preserved=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./pathquill").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-watch-capacity-") as tmp:
        print(json.dumps(demo(binary, Path(tmp).resolve()), separators=(",", ":")))

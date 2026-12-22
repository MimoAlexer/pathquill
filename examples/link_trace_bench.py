"""Audit saved release shortcuts and verify each selected symlink expansion on Linux."""

import argparse
from collections import Counter
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import tempfile
import time

from chain_bench import fields, line, seal
from saved_queries_bench import verify


STATUSES = ("resolved", "missing", "unrecorded", "absolute", "escape",
            "not_directory", "cycle", "depth_limit")
CHAIN = tuple(f"chain-{i:02d}" for i in range(40))
SHARED = {
    "current": "channel", "channel": "release", "here": ".",
    "prior": "old", "old": "removed", "hidden": "private",
    "host": "/opt/tool", "escape": "../outside", "bad": "binary/",
    "spin": "back", "back": "spin",
    **dict(zip(CHAIN, (*CHAIN[1:], "binary"))),
}


def layout(rows):
    count, tail = divmod(rows, 4)
    roots = ("alpha", "beta", "canary", "edge")
    return [(name, count + int(i < tail)) for i, name in enumerate(roots)] + [("idle", 0)]


def routes(label):
    # List the exact intermediate links expanded after the original source.
    # A completed "here" can recur. An active "spin" cannot. With the source
    # consuming hop 1, only 39 more expansions fit in either long route.
    current = "missing" if label == "beta" else "resolved"
    repeated = ("here/here/current", current, ("here", "here", "current", "channel"))
    if label == "canary":
        return (repeated,)
    return (
        ("current", current, ("current", "channel")),
        repeated,
        ("prior", "missing", ("prior", "old")),
        ("hidden", "unrecorded", ("hidden",)),
        ("host", "absolute", ("host",)),
        ("escape", "escape", ("escape",)),
        ("bad", "not_directory", ("bad",)),
        ("spin", "cycle", ("spin", "back")),
        (CHAIN[0], "depth_limit", CHAIN[:-1]),
        (CHAIN[1], "resolved", CHAIN[1:]),
    )


def symlink(target):
    return dict(kind="symlink", mode="0777", target=target)


def entries(roots):
    for label, count in roots:
        if not count:
            continue
        nodes = {name: symlink(target) for name, target in SHARED.items()}
        nodes["binary"] = fields(b"build tool")
        if label != "beta":
            nodes["release"] = fields(label.encode("ascii"))
        for name in sorted(nodes):
            yield line(dict(root=label, path=name, **nodes[name]))
        # The selected source names sort after all shared links and files.
        choices = routes(label)
        for i in range(count):
            target = choices[i % len(choices)][0]
            yield line(dict(root=label, path=f"start-{i:07d}", **symlink(target)))


def traces(roots):
    for label, count in roots:
        choices = routes(label)
        for i in range(count):
            target, status, links = choices[i % len(choices)]
            if status == "resolved":
                continue
            path = f"start-{i:07d}"
            for hop, link in enumerate((path, *links), 1):
                yield line(dict(schema="pathquill.link-step.v1", root=label, path=path,
                                hop=hop, link=link, target=target if hop == 1 else SHARED[link]))
            yield line(dict(schema="pathquill.link.v1", root=label, path=path, target=target,
                            status=status, hops=1 + len(links), resolved_path=None,
                            resolved_kind=None))


def summaries(roots, selected):
    for label, count in roots:
        choices = routes(label)
        totals = Counter()
        for i, (_, status, _) in enumerate(choices):
            if status in selected:
                totals[status] += len(range(i, count, len(choices)))
        yield line(dict(schema="pathquill.links.v1", root=label, links=sum(totals.values()),
                        **{status: totals[status] for status in STATUSES}))


def measure(binary, home, limit_mib, name, flags, expected, code):
    def limits():
        signal.alarm(300)
        if limit_mib:
            size = limit_mib * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (size, size))

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        report = Path(tmp) / "report.ndjson"
        args = [binary, "links", "inventory", "--only", "start-*", "--check",
                "--output", report, *flags]
        with tempfile.TemporaryFile(dir=home) as out, tempfile.TemporaryFile(dir=home) as err:
            start = time.perf_counter()
            with subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err, preexec_fn=limits) as child:
                _, raw, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(raw)
            elapsed = (time.perf_counter() - start) * 1000
            out.seek(0)
            err.seek(0)
            reason = err.read(4096)
            if child.returncode != code or out.read(1) or reason:
                raise SystemExit(f"{name} expected exit {code} and silent streams, "
                                 f"got {child.returncode} with stderr {reason!r}")
        mode = report.lstat().st_mode
        if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
            raise SystemExit("expected a private regular report with mode 0600")
        if set(Path(tmp).iterdir()) != {report}:
            raise SystemExit("unexpected files beside the report")
        with report.open("rb") as stream:
            size = verify(stream, expected)
        print(f"{name:21} {elapsed:9.2f} ms   peak RSS {usage.ru_maxrss:,} KiB   "
              f"exit {code}   {size:,} saved bytes verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=30000, help="source links (default 30000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 40 <= args.rows <= 100000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 40–100000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    roots = layout(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-link-trace-") as tmp:
        home = Path(tmp).resolve()
        # Each active label has the same support graph except beta's absent release.
        header = dict(schema="pathquill.snapshot.v1", roots=[label for label, _ in roots],
                      include=[], exclude=["private"], entries=args.rows + 4 * (len(SHARED) + 2) - 1)
        seal(home / "inventory", header, entries(roots))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} source links, four release roots and one empty root, "
              f"child address space cap {cap}", flush=True)
        measure(binary, home, args.limit_mib, "unresolved trace",
                ("--trace", "--status", "unresolved"), traces(roots), 1)
        for statuses, code in ((("unresolved",), 1), (("missing", "cycle"), 1), (("resolved",), 0)):
            flags = [x for status in statuses for x in ("--status", status)]
            selected = STATUSES[1:] if "unresolved" in statuses else statuses
            measure(binary, home, args.limit_mib, "+".join(statuses) + " summary",
                    ("--summary", *flags), summaries(roots, selected), code)
        if set(home.iterdir()) != {home / "inventory"}:
            raise SystemExit("unexpected files left in the working directory")
        print("PASS  exact expansion traces, filtered totals and status-dependent exit codes")


if __name__ == "__main__":
    main()

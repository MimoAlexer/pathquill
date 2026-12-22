"""Measure sparse digest searches and duplicate grouping in a dense offline inventory."""

import argparse
from collections import Counter
from pathlib import Path
import tempfile

from chain_bench import fields, line, seal
from duplicates_bench import location
from recorded_diff_bench import measure


ROOTS = ("alpha", "idle", "zulu")
CANDIDATES = 192
OMITTED = "item-000000127"


def candidate(group):
    data = b"" if group == 0 else f"release-{group:03d}".encode("ascii") + b"x" * (11 - group % 11)
    return fields(data)


def search(start):
    # Permute the probes. Matching digests are scattered throughout the list.
    for i in range(CANDIDATES):
        digest = candidate(start + (89 * i) % CANDIDATES)["sha256"]
        yield "--sha256"
        yield digest if i % 2 else digest.upper()


def matches(rows):
    # Two empty files, one singleton and the final raw-byte name are
    # deliberate hits. Other hits repeat every 127 paths across labels.
    middle = rows // 2
    groups = {0: 0, middle: 0, 1: 31, rows - 1: 1}
    for ordinal, offset in enumerate(range(127, middle - 1, 127), 1):
        group = 1 if ordinal % 4 == 1 else 2 + ordinal % 29
        groups[offset] = groups[middle + offset] = group
    for i, group in sorted(groups.items()):
        entry = dict(**location(i, rows), **candidate(group))
        if i >= middle:
            entry["mode"] = "0600"
        yield i, entry


def inventory(rows, hits):
    # Larger, unselected duplicates should never crowd out ranked hits.
    large = fields(b"x" * 256)
    target = candidate(1)["sha256"]
    for i in range(rows):
        if i in hits:
            yield line(hits[i])
        elif i % 19 == 0:
            yield line(dict(**location(i, rows), kind="symlink", mode="0777", target=target))
        else:
            value = large if i % 5 == 0 else fields(f"other-{i:09d}".encode("ascii"))
            yield line(dict(**location(i, rows), **value))


def summary(entries):
    for root in ROOTS:
        sizes = [e["size"] for e in entries if e["root"] == root]
        yield line(dict(schema="pathquill.inventory.v1", root=root, entries=len(sizes),
                        files=len(sizes), dirs=0, symlinks=0, fifos=0, sockets=0,
                        blocks=0, chars=0, bytes=sum(sizes)))


def ranked(entries, limit):
    # The sparse list starts in canonical label and raw path order. Stable
    # sorting preserves that order at ties, including the non-UTF-8 name.
    for entry in sorted(entries, key=lambda e: -e["size"])[:limit]:
        yield line(dict(schema="pathquill.entry.v1", **entry))


def duplicates(entries, compact):
    # The default minimum is one byte. Omission removes two members
    # before grouping, while eligible singletons still enter the totals.
    files = [e for e in entries if e["size"] and e["path"] != OMITTED]
    groups = Counter((e["size"], e["sha256"]) for e in files)
    if compact:
        yield line(dict(schema="pathquill.duplicates.v1", files=len(files),
                        bytes=sum(e["size"] for e in files),
                        groups=sum(n > 1 for n in groups.values()),
                        duplicate_paths=sum(n for n in groups.values() if n > 1),
                        extra_paths=len(files) - len(groups),
                        extra_bytes=sum(size * (n - 1) for (size, _), n in groups.items())))
        return
    for entry in files:
        copies = groups[entry["size"], entry["sha256"]]
        if copies > 1:
            key = {k: entry[k] for k in ("root", "path", "path_hex") if k in entry}
            yield line(dict(schema="pathquill.duplicate.v1", **key, size=entry["size"],
                            sha256=entry["sha256"], copies=copies))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=50000, help="inventory paths (default 50000)")
    parser.add_argument("--chunk-entries", type=int, help="batch size for duplicate grouping")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1024 <= args.rows <= 300000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1024–300000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    hits = dict(matches(args.rows))
    entries = hits.values()
    batch = args.chunk_entries or min(31, len(hits) // 4)
    top = min(17, len(hits) // 2)
    with tempfile.TemporaryDirectory(prefix="pq-digest-") as tmp:
        home = Path(tmp).resolve()
        folder = home / "recording"
        folder.mkdir(mode=0o700)
        header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[],
                      entries=args.rows)
        seal(folder / "base.pq", header, inventory(args.rows, hits))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} paths, {CANDIDATES} digest probes, {len(hits):,} matching files, "
              f"batches of {batch}, child address space cap {cap}", flush=True)

        # A baseline-only recording exercises stored queries without any
        # live files. The shared runner adds --check, --output and --stream-steps.
        common = ("--recording", "recording")
        wanted = (*common, *search(0))
        absent = (*common, *search(CANDIDATES))
        copies = (*wanted, "--omit", OMITTED, "--chunk-entries", str(batch))
        measure(binary, home, args.limit_mib, "inspect hits", (*wanted, "--summary"),
                summary(entries), 1, query="inspect")
        measure(binary, home, args.limit_mib, f"largest {top}", (*wanted, "--largest", str(top)),
                ranked(entries, top), 1, query="inspect")
        measure(binary, home, args.limit_mib, "inspect absent", (*absent, "--summary"),
                summary(()), 0, query="inspect")
        measure(binary, home, args.limit_mib, "duplicate paths", copies,
                duplicates(entries, False), 1, query="duplicates")
        measure(binary, home, args.limit_mib, "duplicate totals", (*copies, "--summary"),
                duplicates(entries, True), 1, query="duplicates")
        if set(home.iterdir()) != {folder} or set(folder.iterdir()) != {folder / "base.pq"}:
            raise SystemExit("unexpected files left after digest queries")
        print("PASS  mixed-case digest selection, ranked ties, zero-hit summaries and copy counts")


if __name__ == "__main__":
    main()

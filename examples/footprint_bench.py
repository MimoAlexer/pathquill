"""Check full and byte-ranked directory footprints from a synthetic sparse inventory."""

import argparse
from itertools import islice
from pathlib import Path
import tempfile

from chain_bench import line, seal
from external_growth_bench import layout, location
from growth_bench import metadata
from recorded_diff_bench import measure


SPECIAL = ("dir", "symlink", "fifo", "socket", "block", "char")
FIXED = 10  # Ten extra entries per active root, in five depth-two buckets.


def package(i):
    return f"pack-{i // 256:06d}/node-{i % 256:03d}".encode("ascii")


def inventory(roots):
    for label, count in roots:
        if not count:
            continue

        def emit(path, kind):
            if isinstance(kind, int):
                fields = metadata(kind)
            elif kind == "symlink":
                fields = dict(kind=kind, mode="0777", target="../target")
            else:
                fields = dict(kind=kind, mode="0755" if kind == "dir" else "0600")
            return line(dict(**location(label, path), **fields))

        # The selected directory counts beside its direct siblings. The
        # nested leaves coalesce at depth two and split at greater depths.
        yield emit(b"!build/a.item", 8)
        yield emit(b"!build/m.item", "dir")
        yield emit(b"!build/m.item/deeper/c.item", "char")
        yield emit(b"!build/m.item/sub/f.item", 3)
        yield emit(b"!build/z.item", 5)
        yield emit(b".note.item", 12)
        phase = 0 if label == "alpha" else 3
        for i in range(count - FIXED):
            slot = (i + phase) % 16
            name = b"/cache/leaf.item" if i % 2 else b"/leaf.item"
            yield emit(package(i) + name, slot if slot < 10 else SPECIAL[slot - 10])
        yield emit(b"root.item", "dir")
        yield emit(b"root.item/z.item", "fifo")
        yield emit(b"\xff-tail/a.item", "socket")
        yield emit(b"\xff-tail/z.item", "symlink")


def row(label, path, size, files=0, dirs=0, symlinks=0, fifos=0, sockets=0,
        blocks=0, chars=0, depth=2):
    total = files + dirs + symlinks + fifos + sockets + blocks + chars
    return line(dict(schema="pathquill.footprint.v1", **location(label, path),
                     depth=depth, entries=total, files=files, dirs=dirs, symlinks=symlinks,
                     fifos=fifos, sockets=sockets, blocks=blocks, chars=chars, bytes=size))


def expected(roots, ranked=False):
    # Enumerate scores directly. Within each score, the literal dot sorts
    # after !build and before pack-. No report is materialized or sorted.
    for score in (range(13, -1, -1) if ranked else (None,)):
        for label, count in roots:
            if not count:
                continue
            if score in (None, 13):
                yield row(label, b"!build", 13, files=2, dirs=1)
            if score in (None, 3):
                yield row(label, b"!build/m.item", 3, files=1, chars=1)
            if score in (None, 12):
                yield row(label, b".", 12, files=1, dirs=1)
            for i in range(count - FIXED):
                slot = (i + (3 if label == "zulu" else 0)) % 16
                size = slot if slot < 10 else 0
                if score is not None and size != score:
                    continue
                # One file (possibly empty) or one of the six other kinds.
                index = max(0, slot - 9)
                counts = [0] * 7
                counts[index] = 1
                yield row(label, package(i), size, *counts)
            if score in (None, 0):
                yield row(label, b"root.item", 0, fifos=1)
                yield row(label, b"\xff-tail", 0, symlinks=1, sockets=1)


def root_totals(roots):
    for label, count in roots:
        if not count:
            continue
        phase = 3 if label == "zulu" else 0
        freq = [len(range((i - phase) % 16, count - FIXED, 16)) for i in range(16)]
        size = 28 + sum(i * freq[i] for i in range(10))
        yield row(label, b".", size, files=4 + sum(freq[:10]), dirs=2 + freq[10],
                  symlinks=1 + freq[11], fifos=1 + freq[12], sockets=1 + freq[13],
                  blocks=freq[14], chars=1 + freq[15], depth=0)


def deepest(roots):
    for label, count in roots:
        if count:
            yield row(label, b"!build", 13, files=2, dirs=1, depth=512)
            yield row(label, b"!build/m.item/deeper", 0, chars=1, depth=512)
            yield row(label, b"!build/m.item/sub", 3, files=1, depth=512)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=60000, help="inventory paths (default 60000)")
    parser.add_argument("--chunk-entries", type=int, help="external ordering batch size")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 64 <= args.rows <= 300000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 64–300000 rows and 0–32768 MiB")
    if args.chunk_entries is not None and not 1 <= args.chunk_entries <= 1000000:
        parser.error("use 1–1000000 chunk entries")
    binary = args.binary.resolve(strict=True)
    roots = layout(args.rows)
    batch = args.chunk_entries or min(1024, args.rows // 32)
    buckets = sum(n - FIXED + 5 for _, n in roots if n)
    limit = buckets - buckets // 5  # Cut through the zero-byte ties.
    with tempfile.TemporaryDirectory(prefix="pq-footprint-") as tmp:
        home = Path(tmp).resolve()
        folder = home / "recording"
        folder.mkdir(mode=0o700)
        header = dict(schema="pathquill.snapshot.v1", roots=[root for root, _ in roots],
                      include=["**/*.item"], exclude=[], entries=args.rows)
        seal(folder / "base.pq", header, inventory(roots))
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} paths, {buckets:,} depth-two buckets, batches of {batch:,}, "
              f"child address space cap {cap}", flush=True)

        def check(name, depth, flags, oracle):
            options = ("--recording", "recording", "--summary", "--depth", str(depth), *flags)
            measure(binary, home, args.limit_mib, name, options, oracle, 1, query="inspect")

        chunks = ("--chunk-entries", str(batch))
        check("full external", 2, chunks, expected(roots))
        check(f"largest {limit:,}", 2, (*chunks, "--largest", str(limit)),
              islice(expected(roots, True), limit))
        check("largest 17", 2, ("--largest", "17"), islice(expected(roots, True), 17))
        check("root totals", 0, (), root_totals(roots))
        check("deep parents", 512, ("--only", "!build/**"), deepest(roots))
        if set(home.iterdir()) != {folder} or set(folder.iterdir()) != {folder / "base.pq"}:
            raise SystemExit("unexpected files left after inventory footprint reports")
        print("PASS  all seven kinds, sparse parents, raw path order and zero-byte ties")


if __name__ == "__main__":
    main()

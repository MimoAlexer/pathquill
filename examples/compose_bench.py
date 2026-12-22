"""Benchmark offline selection and simultaneous root renaming under a child memory cap."""

import argparse
import hashlib
from pathlib import Path
import stat
import tempfile

from chain_bench import fields, line, run, seal


# The input sequence, selected label order and destination order all differ.
INPUTS = (
    ("west", ("delta", "idle", "zulu")),
    ("east", ("alpha", "charlie", "empty")),
    ("central", ("beta", "ignored")),
)
LABELS = ("empty", "delta", "zulu", "alpha", "idle", "beta", "charlie")
RENAMES = ("alpha=zulu", "charlie=aa", "empty=zz", "zulu=alpha")

# Independent expected order, expressed as (destination, original).
EXPECTED = (
    ("aa", "charlie"), ("alpha", "zulu"), ("beta", "beta"), ("delta", "delta"),
    ("idle", "idle"), ("zulu", "alpha"), ("zz", "empty"),
)


def counts(rows):
    live = ("alpha", "beta", "charlie", "delta", "zulu")
    quotient, remainder = divmod(rows, len(live))
    sizes = {label: quotient + int(i < remainder) for i, label in enumerate(live)}
    sizes.update(empty=0, idle=0, ignored=max(1, rows // 10))
    return sizes


def header(labels, rows):
    return dict(schema="pathquill.snapshot.v1", roots=labels, include=["**/*.dat"],
                exclude=["**/scratch"], entries=rows)


def records(plan, sizes):
    for destination, source in plan:
        for i in range(sizes[source]):
            # Shared paths across roots, source-specific content, and a final
            # invalid UTF-8 name whose raw bytes sort last under each label.
            if i + 1 == sizes[source]:
                name = dict(path=None, path_hex=b"\xff.dat".hex())
            else:
                name = dict(path=f"group-{i // 1000:05d}/row-{i % 1000:04d}.dat")
            if i % 4096 == 4095:
                meta = dict(kind="symlink", mode="0777", target=f"../{source}-{i}")
            else:
                meta = fields(f"{source}:{i:09d}".encode("ascii"))
            yield line(dict(root=destination, **name, **meta))


def verify(output, sizes, rows):
    info = output.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise SystemExit("expected a new private regular file with mode 0600")
    expected = header([dest for dest, _ in EXPECTED], rows)
    digest = hashlib.sha256(line(expected))
    seen = 0
    with output.open("rb") as stream:
        actual_header = stream.readline(4096)
        for record in records(EXPECTED, sizes):
            seen += 1
            if stream.read(len(record)) != record:
                raise SystemExit(f"composed bytes differ at record {seen:,}")
            digest.update(record)
        if seen != rows or stream.read(1):
            raise SystemExit("incorrect output count or trailing data")
    if actual_header != line(dict(expected, sha256=digest.hexdigest())):
        raise SystemExit("composed labels, filter policy, count or checksum differ")
    return info.st_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=180000, help="selected paths (default 180000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    sizes = counts(args.rows)
    with tempfile.TemporaryDirectory(prefix="pq-compose-") as tmp:
        home = Path(tmp).resolve()
        for name, labels in INPUTS:
            total = sum(sizes[label] for label in labels)
            seal(home / name, header(labels, total), records(zip(labels, labels), sizes))
        flags = [value for label in LABELS for value in ("--label", label)]
        for rename in RENAMES:
            flags.extend(("--rename", rename))
        output = home / "composed"
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{len(INPUTS)} inputs, {args.rows:,} selected paths, {sizes['ignored']:,} skipped, "
              f"child address space cap {cap}", flush=True)
        # The shared runner measures the child with Linux wait4. Input creation
        # and the streaming reference comparison are outside the timed region.
        if run(binary, home, args.limit_mib, "compose", *flags, "--output", output,
               *(name for name, _ in INPUTS)):
            raise SystemExit("compose --output wrote to stdout")
        length = verify(output, sizes, args.rows)
        if {path.name for path in home.iterdir()} != {name for name, _ in INPUTS} | {output.name}:
            raise SystemExit("unexpected files left after composition")
        print(f"PASS  all {length:,} output bytes verified across {len(EXPECTED)} labels, "
              "including the simultaneous swap and renamed empty root")


if __name__ == "__main__":
    main()

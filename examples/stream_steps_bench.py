"""Benchmark bounded streaming verification and replay with three dense saved deltas."""

import argparse
from pathlib import Path
import tempfile

from chain_bench import check_output, fields, line, run, seal


def location(rows, index):
    # The removed and reinserted middle path is the first name under zulu.
    # Both roots keep their labels even for a one-row smoke test.
    root = "alpha" if index < rows // 2 + 1 else "zulu"
    if index == rows + 3:
        return dict(root=root, path=None, path_hex="ff")
    return dict(root=root, path=f"entry-{index:09d}")


def metadata(version, index):
    # All surviving regular files change at every step.
    return fields(f"v{version}/file-{index:09d}".encode("ascii") + b"x" * version)


def fixtures(home, rows, *, save_expected=True):
    base = home / "base"
    expected = home / "expected" if save_expected else None
    middle = rows // 2 + 1

    # Derive the snapshot seals directly from the four inventories. No
    # intermediate snapshots need files, and no patch is used as an oracle.
    def records(version):
        ranges = (range(1, rows + 1), range(rows + 3), range(1, rows + 2), range(rows + 4))
        for i in ranges[version]:
            if version == 1 and i == middle:
                continue
            yield line(dict(**location(rows, i), **metadata(version, i)))

    seals = []
    sizes = (rows, rows + 2, rows + 1, rows + 4)
    for version, path in enumerate((base, None, None, expected)):
        header = dict(schema="pathquill.snapshot.v1", roots=["alpha", "idle", "zulu"],
                      include=[], exclude=[], entries=sizes[version])
        seals.append(seal(path, header, records(version)))

    # The union of adjacent key sets is contiguous in each transition.
    # Step 1 drops one middle key. Step 2 restores it and drops both ends.
    # Step 3 puts every key, including the new final non-UTF-8 name.
    def operations(version, changes, drops):
        for i in range(changes):
            record = location(rows, i)
            if i in drops:
                record.update(op="drop")
            else:
                record.update(op="put", **metadata(version, i))
            yield line(record)

    steps = []
    plans = ((rows + 3, {middle}), (rows + 3, {0, rows + 2}), (rows + 4, set()))
    for version, (changes, drops) in enumerate(plans, 1):
        path = home / f"step-{version}"
        header = dict(schema="pathquill.delta.v1", base=seals[version - 1],
                      target=seals[version], changes=changes)
        seal(path, header, operations(version, changes, drops))
        steps.append(path)
    receipt = line(dict(schema="pathquill.chain.v1", valid=True, deltas=3, entries=sizes[-1],
                        base=seals[0], target=seals[-1]))
    return base, steps, expected, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rows", type=int, default=100000, help="base paths (default 100000)")
    parser.add_argument("--limit-mib", type=int, default=48,
                        help="child address space in MiB (default 48, 0 disables)")
    parser.add_argument("--compare", action="store_true",
                        help="also time ordinary mode without an address-space limit")
    args = parser.parse_args()
    if not 1 <= args.rows <= 1000000 or not 0 <= args.limit_mib <= 32768:
        parser.error("use 1–1000000 rows and 0–32768 MiB")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-stream-steps-") as tmp:
        home = Path(tmp).resolve()
        base, steps, expected, receipt = fixtures(home, args.rows)
        actual = home / "replayed"
        cap = f"{args.limit_mib} MiB" if args.limit_mib else "off"
        print(f"{args.rows:,} base paths, {3 * args.rows + 10:,} operations across three deltas, "
              f"{args.rows + 4:,} final paths, child address space cap {cap}", flush=True)

        # The optional comparison runs after generation on the same fixture.
        # Only the streamed mode is expected to fit the supplied cap.
        inputs = {base, expected, *steps}
        if args.compare:
            print("Ordinary mode, no address-space cap", flush=True)
            ordinary = home / "ordinary"
            if run(binary, home, 0, "verify", base, *steps) != receipt:
                raise SystemExit("unexpected ordinary receipt")
            if run(binary, home, 0, "replay", base, *steps, "--output", ordinary):
                raise SystemExit("ordinary saved replay wrote to stdout")
            check_output(expected, ordinary)
            inputs.add(ordinary)
        print("Streaming mode", flush=True)
        # The shared Linux wait4 runner measures only each CLI process.
        if run(binary, home, args.limit_mib, "verify", base, *steps, "--stream-steps") != receipt:
            raise SystemExit("unexpected verification receipt or endpoint digests")
        if run(binary, home, args.limit_mib, "replay", base, *steps, "--output", actual,
               "--stream-steps"):
            raise SystemExit("saved replay wrote to stdout")
        check_output(expected, actual)
        if set(home.iterdir()) != inputs | {actual}:
            raise SystemExit("unexpected files left after streaming the chain")
        print(f"PASS  exact receipt and {actual.stat().st_size:,} replay bytes verified, mode 0600")


if __name__ == "__main__":
    main()

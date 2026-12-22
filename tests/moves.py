"""Independent move and per-root summary oracle. Use generated trees only."""

import hashlib
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from itertools import zip_longest
from pathlib import Path

ROOTS = ("zeta", "void", "idle", "alpha")
SEED = 0x1A110
EVENTS = ("added", "removed", "modified", "replaced", "moved")


def file(data, mode=0o640):
    return "file", mode, data


def link(target):
    return "symlink", 0o777, target


def fixtures(seed):
    a = {label: {} for label in ROOTS}
    a["idle"]["same"] = file(b"same")
    b = {label: dict(rows) for label, rows in a.items()}
    if seed == SEED:
        a["alpha"] = {
            "z-source": file(b"unique", 0o600), "a-source": file(b""),
            "dupe": file(b"d"), "stable": file(b"d"),
            "two-a": file(b"2"), "two-b": file(b"2"), "one": file(b"1"),
            "occupied": link("."), "old": file(b"cannot overwrite"),
            "persists": file(b"cannot vacate"), "pointer": link("missing"),
            "depart": file(b"cross-root"), "other": file(b"both roots"),
            "unchanged": file(b"mode"), "left": file(b"L"), "right": file(b"R"),
            "hidden.skip": file(b"unique"), "total": file(b"x" * 257),
        }
        b["alpha"] = {
            "a-dest\n雪": file(b"unique", 0o750), "z-dest": file(b""),
            "dupe-new": file(b"d"), "stable": file(b"d"),
            "two-new": file(b"2"), "one-a": file(b"1"), "one-b": file(b"1"),
            "occupied": file(b"cannot overwrite"), "persists": link("."),
            "copy": file(b"cannot vacate"), "new-pointer": link("missing"),
            "renamed": file(b"both roots"), "unchanged": file(b"mode", 0o750),
            "left": file(b"R"), "right": file(b"L"), "hidden.skip": file(b"unique"),
        }
        a["zeta"] = {"old": file(b"both roots"), "old-dir": ("dir", 0o750, None),
                     "old-dir/child": file(b"nested")}
        b["zeta"] = {"new": file(b"both roots"), "arrive": file(b"cross-root"),
                     "new-dir": ("dir", 0o750, None), "new-dir/child": file(b"nested")}
        return a, b

    rng = random.Random(seed)
    for label in ("alpha", "zeta"):
        for tree in (a[label], b[label]):
            for i in range(20):
                if rng.randrange(3):
                    # Small alphabet creates both repeated and unique contents.
                    data = bytes([rng.randrange(12)]) * rng.randrange(1, 3)
                    tree[f"item-{i}"] = (file(data, rng.choice((0o600, 0o740)))
                                        if rng.randrange(5) else link("missing"))
        a[label]["only-before"] = file(b"\0payload")
        b[label]["only-after"] = file(b"\0payload", 0o755)
    return a, b


def metadata(entry):
    if entry is None:
        return None
    kind, mode, data = entry
    result = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        result.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    elif kind == "symlink":
        result.update(target=data)
    return result


def matches(before, after):
    # Brute-force raw byte equality over each entire tree. Do not use hashes
    # or restrict uniqueness checks to the changed paths.
    pairs = {}
    for old in before.keys() - after.keys():
        kind, _, data = before[old]
        if kind != "file":
            continue
        def copies(tree):
            return [p for p, (k, _, value) in tree.items() if k == "file" and value == data]
        candidates = copies(after)
        if len(copies(before)) == len(candidates) == 1 and candidates[0] not in before:
            pairs[candidates[0]] = old
    return pairs


def expected(left, right, moves):
    rows, summaries = [], []
    for root in sorted(ROOTS):
        a, b = left[root], right[root]
        pairs = matches(a, b) if moves else {}
        counts = Counter()
        for path in sorted((a.keys() | b.keys()) - set(pairs.values())):
            before, after = a.get(pairs.get(path, path)), b.get(path)
            if path in pairs:
                event = "moved"
            elif before == after:
                continue
            elif before is None:
                event = "added"
            elif after is None:
                event = "removed"
            elif before[0] != after[0]:
                event = "replaced"
            else:
                event = "modified"
            counts[event] += 1
            row = dict(schema="pathquill.change.v1", root=root, event=event, path=path,
                       before=metadata(before), after=metadata(after))
            if path in pairs:
                row.update(from_path=pairs[path], basis="unique-file-content")
            rows.append(row)

        sizes = [[len(data) for kind, _, data in tree.values() if kind == "file"]
                 for tree in (a, b)]
        old, new = map(sum, sizes)
        summaries.append(dict(schema="pathquill.summary.v1", root=root, changes=sum(counts.values()),
                              files_before=len(sizes[0]), files_after=len(sizes[1]),
                              bytes_before=old, bytes_after=new, bytes_delta=new - old,
                              **{event: counts[event] for event in EVENTS}))
    return rows, summaries


def materialize(base, inventory):
    selected = {}
    for label, entries in inventory.items():
        (base / label).mkdir(parents=True)
        selected[label] = {}
        for name, entry in sorted(entries.items()):
            kind, mode, data = entry
            path = base / label / name
            if kind == "dir":
                path.mkdir()
            elif kind == "file":
                path.write_bytes(data)
            else:
                path.symlink_to(data)
            if kind != "symlink":
                path.chmod(mode)
            if not name.endswith(".skip"):
                selected[label][name] = entry
    return selected


def run_case(binary, seed, base):
    calls = 0

    def run(args, code=0):
        nonlocal calls
        calls += 1
        p = subprocess.run([binary, *args], cwd=base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=5)
        if p.returncode != code:
            raise AssertionError(f"{args}: exit {p.returncode}, wanted {code}: {p.stderr!r}")
        return p.stdout

    def roots(name):
        return [arg for label in ROOTS for arg in ("--root", f"{label}={name}/{label}")]

    trees = {}
    for name, fixture in zip(("a", "b"), fixtures(seed)):
        trees[name] = materialize(base / name, fixture)
        (base / f"{name}.ndjson").write_bytes(run(["snapshot", *roots(name), "--exclude", "*.skip"]))

    cases = [("a", "b")]
    if seed == SEED:
        cases.extend([("b", "a"), ("a", "a")])
    for left, right in cases:
        for moves, summary in ((True, False), (True, True), (False, True)):
            rows, totals = expected(trees[left], trees[right], moves)
            wanted = totals if summary else rows
            flags = (["--moves"] if moves else []) + (["--summary"] if summary else [])
            files = [f"{left}.ndjson", f"{right}.ndjson"]
            commands = [
                (["diff", *flags, *files], 0),
                (["diff", "--check", *flags, *files], int(bool(rows))),
                (["check", *flags, files[0], *roots(right)], int(bool(rows))),
            ]
            # Exhaust the flag matrix for the hand-built cases, then rotate
            # the entry point per seed and output mode to limit subprocesses.
            if seed != SEED:
                commands = [commands[(seed + 2 * moves + summary) % len(commands)]]
            for args, code in commands:
                raw = run(args, code)
                if raw and not raw.endswith(b"\n"):
                    raise AssertionError(f"{args}: unterminated NDJSON")
                actual = [json.loads(line.decode()) for line in raw.split(b"\n")[:-1]]
                for i, (got, want) in enumerate(zip_longest(actual, wanted), 1):
                    if json.dumps(got, sort_keys=True) != json.dumps(want, sort_keys=True):
                        raise AssertionError(f"{args} row {i}: got {got!r}, wanted {want!r}")
    return calls


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(f"usage: {sys.argv[0]} ./pathquill [seed]")
    binary = Path(sys.argv[1]).resolve(strict=True)
    seeds = [int(sys.argv[2], 0)] if len(sys.argv) == 3 else range(SEED, SEED + 13)
    calls = 0
    for seed in seeds:
        try:
            with tempfile.TemporaryDirectory(prefix="pathquill-moves-") as tmp:
                calls += run_case(binary, seed, Path(tmp))
        except Exception:
            print(f"Reproduce with python3 tests/moves.py {binary} {seed:#x}", file=sys.stderr)
            raise
    print(f"PASS: {len(seeds)} move/summary fixtures ({calls} CLI invocations)")


if __name__ == "__main__":
    main()

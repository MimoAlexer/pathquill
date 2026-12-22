"""Randomized black-box diff --moves tests. Run with the binary and optional seed."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile


FIRST = 0x51A7E0
ROOTS = ("alpha", "empty", "idle", "omega")
MODES = (0o600, 0o640, 0o755)
PREFIXES = (b"src/", b"src/private/", b"archive/", b"00-shadow/", b"zz-shadow/")
MARKS = (b"!", b".", b"Z", b"\n", b"\x01", b'"\\', "雪".encode(), b"\x80", b"\xff")
KINDS = ("added", "removed", "modified", "replaced", "moved")


def file(data, mode=0o640):
    return "file", mode, data


def inventories(seed):
    rng = random.Random(seed)
    old = {label: {} for label in ROOTS}
    new = {label: {} for label in ROOTS}
    idle = {b"stable.dat": file(b"unique")}
    old["idle"], new["idle"] = idle, dict(idle)

    def path(tag, prefix=None):
        return (prefix or rng.choice(PREFIXES)) + rng.choice(MARKS) + tag.encode() + b".dat"

    def regular(payload):
        return file(payload, rng.choice(MODES))

    for label in ("alpha", "omega"):
        a, b = old[label], new[label]
        for i in range(rng.randrange(4, 18)):
            key = path(f"stable-{i}")
            a[key] = b[key] = regular(bytes([i % 4]))
        # Alternate between no changes, no added/removed names, and cross-root
        # candidates with no same-root counterpart. These paths need no pairing.
        scenario = seed % 16
        if scenario == 0:
            continue
        if scenario == 1:
            for i, key in enumerate(sorted(a)[::2]):
                b[key] = ("fifo", 0o600, None) if i % 2 else file(b"edit", 0o750)
            continue
        if scenario == 2:
            for i in range(8):
                (a if label == "alpha" else b)[path(f"cross-{i}")] = regular(bytes([20 + i]))
            continue

        # Competing matches, hidden duplicates before and after visible rows,
        # and a third path that changes signature on one side only.
        for i, (n, m) in enumerate(((2, 1), (1, 2), (2, 2), (1, 1), (1, 1), (1, 1))):
            payload = bytes([40 + i]) * rng.randrange(1, 10)
            for j in range(n):
                a[path(f"left-{i}-{j}", b"src/")] = regular(payload)
            for j in range(m):
                b[path(f"right-{i}-{j}", b"src/")] = regular(payload)
            if i >= 3:
                shadow = (b"src/private/", b"00-shadow/", b"zz-shadow/")[i - 3]
                witness = path(f"witness-{i}", shadow)
                a[witness] = regular(payload if i != 5 else b"prior")
                b[witness] = a[witness] if i == 3 else regular(payload if i == 5 else b"later")
        if scenario == 3:
            continue  # No eligible moves despite many apparent pairs.

        # Both roots contain the same unique payload. One source sorts after
        # its destination. Another sorts before it, and mode changes survive.
        a[b"src/\xff-old.dat"] = file(b"unique", 0o600)
        b[b"src/\x80-new.dat"] = file(b"unique", 0o755)
        a[b"src/!empty.dat"] = regular(b"")
        b[b"src/z-empty.dat"] = regular(b"")
        for i in range(rng.randrange(3, 9)):
            data = bytes([60 + i]) * rng.randrange(1, 8)
            a[path(f"move-old-{i}")] = regular(data)
            b[path(f"move-new-{i}")] = regular(data)

        # An occupied destination or a surviving source rules out a move,
        # even if the content occurs exactly once per inventory.
        src, dst = path("overwrite-src", b"src/"), path("overwrite-dst", b"src/")
        a[src], a[dst], b[dst] = regular(b"taken"), regular(b"prior destination"), regular(b"taken")
        src, dst = path("retyped-src", b"src/"), path("retyped-dst", b"src/")
        a[src], b[src], b[dst] = regular(b"retype"), ("dir", 0o750, None), regular(b"retype")
        swap = [path("swap-a", b"src/"), path("swap-b", b"src/")]
        a[swap[0]], a[swap[1]] = regular(b"first"), regular(b"second")
        b[swap[0]], b[swap[1]] = a[swap[1]], a[swap[0]]
        key = path("chmod", b"src/")
        a[key], b[key] = file(b"mode", 0o600), file(b"mode", 0o750)
        a[path("old-link")] = b[path("new-link")] = ("symlink", 0o777, b"missing-\xff")
        # Independent sparse tails vary collision frequencies and entry kinds.
        for i in range(18):
            key = path(f"noise-{i}")
            for side in (a, b):
                if rng.randrange(4):
                    side[key] = rng.choice((regular(bytes([rng.randrange(7)])),
                                            ("fifo", 0o600, None), ("symlink", 0o777, b"link")))
    return old, new


def raw(name, data):
    try:
        return {name: data.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": data.hex()}


def fields(entry):
    if entry is None:
        return None
    kind, mode, value = entry
    result = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        result.update(size=len(value), sha256=hashlib.sha256(value).hexdigest())
    elif kind == "symlink":
        result.update(raw("target", value))
    return result


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def snapshot(tree):
    # Sparse policy: the *.dat entries are selected, their parent directories are not.
    rows = [dict(root=root, **raw("path", path), **fields(tree[root][path]))
            for root in ROOTS for path in sorted(tree[root])]
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=["**/*.dat"],
                  exclude=[], entries=len(rows))
    body = b"".join(map(line, rows))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def selection(seed):
    # Include both matching endpoints, only one, or neither. Ancestor omissions
    # also apply when the directory is absent from the captured metadata.
    if seed % 13 == 0:
        return (), ("absent/**",), ()
    rng = random.Random(seed + 101)
    labels = rng.choice(((), ("omega", "alpha"), ("idle", "alpha", "empty"), ("omega",)))
    only = rng.choice((("src/**",), ("src/**", "archive/**"), ("**/*.dat",), ()))
    omit = ["**/private", "00-shadow", "zz-shadow"]
    if seed % 4 == 0:
        omit.append("src/*-old.dat")
    if seed % 4 == 1:
        omit.append("src/*-new.dat")
    rng.shuffle(omit)
    return labels, only, omit


def matcher(pattern):
    expr = b""
    for part in pattern.encode().split(b"/"):
        expr += (b"(?:[^/]+/)*" if part == b"**" else
                 re.escape(part).replace(rb"\*", b"[^/]*") + b"/")
    return re.compile(expr).fullmatch


def pairs(a, b):
    # Independent brute force: compare literal payloads across ALL regular paths
    # in the current root, including persistent and filtered entries.
    def occurrences(tree, data):
        return [k for k, (kind, _, value) in tree.items() if kind == "file" and value == data]

    result = {}
    for dst in b.keys() - a.keys():
        kind, _, value = b[dst]
        if kind != "file":
            continue
        sources = occurrences(a, value)
        if len(sources) == len(occurrences(b, value)) == 1 and sources[0] not in b:
            result[dst] = sources[0]
    return result


def reference(old, new, view):
    labels, only, omit = view
    include, exclude = list(map(matcher, only)), list(map(matcher, omit))

    def visible(path):
        key = path + b"/"
        if include and not any(fn(key) for fn in include):
            return False
        prefixes = (key[:i + 1] for i, c in enumerate(key) if c == ord("/"))
        return not any(fn(part) for part in prefixes for fn in exclude)

    rows, totals = [], []
    for root in sorted(labels or ROOTS):
        a, b = old[root], new[root]
        keys = {k for k in a.keys() | b.keys() if visible(k)}
        moves = {dst: src for dst, src in pairs(a, b).items() if dst in keys and src in keys}
        counts = Counter()
        for path in sorted(keys - set(moves.values())):
            before, after = a.get(moves.get(path, path)), b.get(path)
            if path in moves:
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
            row = dict(schema="pathquill.change.v1", root=root, **raw("path", path), event=event)
            if event == "moved":
                row.update(raw("from_path", moves[path]), basis="unique-file-content")
            row.update(before=fields(before), after=fields(after))
            rows.append(row)
        sizes = [[len(tree[k][2]) for k in keys if k in tree and tree[k][0] == "file"]
                 for tree in (a, b)]
        left, right = map(sum, sizes)
        totals.append(dict(schema="pathquill.summary.v1", root=root, changes=sum(counts.values()),
                           **{kind: counts[kind] for kind in KINDS},
                           files_before=len(sizes[0]), files_after=len(sizes[1]),
                           bytes_before=left, bytes_after=right, bytes_delta=right - left))
    return rows, totals


def exercise(binary, base, seed):
    old, new = inventories(seed)
    (base / "before").write_bytes(snapshot(old))
    (base / "after").write_bytes(snapshot(new))
    all_rows = ((), (), ())
    selected = selection(seed)

    def run(reverse, view, summary, check):
        left, right = (new, old) if reverse else (old, new)
        rows, totals = reference(left, right, view)
        expected = b"".join(map(line, totals if summary else rows))
        options = [("--moves",)]
        for flag, items in zip(("--label", "--only", "--omit"), view):
            options.extend((flag, item) for item in items)
        if summary:
            options.append(("--summary",))
        if check:
            options.append(("--check",))
        if summary != reverse:
            options.reverse()
        args = ["diff", *(word for opt in options for word in opt)]
        args += ["after", "before"] if reverse else ["before", "after"]
        result = subprocess.run([binary, *args], cwd=base, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=12)
        status = int(check and bool(rows))
        if result.returncode != status:
            raise AssertionError(f"{args}: exit {result.returncode}, wanted {status}, stderr {result.stderr!r}")
        if result.stdout != expected:
            first = next((i for i, (x, y) in enumerate(zip(expected, result.stdout)) if x != y),
                         min(len(expected), len(result.stdout)))
            segment = slice(max(first - 80, 0), first + 160)
            raise AssertionError(f"{args}: byte {first}, expected {expected[segment]!r}, "
                                 f"got {result.stdout[segment]!r}")

    run(False, all_rows, False, False)
    run(False, selected, False, True)
    run(False, selected, True, True)
    run(True, all_rows, bool(seed % 2), True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("seed", nargs="?", type=lambda s: int(s, 0))
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    seeds = [args.seed] if args.seed is not None else range(FIRST, FIRST + 32)
    for seed in seeds:
        try:
            with tempfile.TemporaryDirectory(prefix="pathquill-stream-moves-") as tmp:
                exercise(binary, Path(tmp), seed)
        except Exception:
            print(f"Reproduce: python3 {sys.argv[0]} {binary} {seed:#x}", file=sys.stderr)
            raise
    print(f"PASS: {len(seeds)} seeded manifest pairs ({4 * len(seeds)} CLI invocations)")


if __name__ == "__main__":
    main()

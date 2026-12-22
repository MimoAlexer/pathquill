"""Black-box differential checks. Run: python3 tests/oracle.py ./pathquill [seed]."""

import hashlib
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FIRST_SEED = 0xC0FFEE
ROOTS = ("zeta", "alpha")  # Intentionally reverse the desired output order.
FILTERS = (
    ([], []),
    (["**/*.txt"], ["private", "**/cache"]),
    (["src/**", "*.txt"], ["src/nested/**", "**/*.tmp"]),
    (["**/??", "**/?.txt", "**/[x]*"], []),
    (["**/cache/**"], ["**/cache"]),
    (["**"], ["**/*.txt", "src/**/deep"]),
    (["src/**/deep/**/keep.txt", "a*b"], []),
    (["**/nothing"], []),
)


def compile_glob(pattern):
    # Match bytes in a slash-terminated path so ** always consumes whole segments.
    regex = b""
    for part in pattern.encode().split(b"/"):
        if part == b"**":
            regex += b"(?:[^/]+/)*"
        else:
            regex += re.escape(part).replace(rb"\*", b"[^/]*").replace(rb"\?", b"[^/]") + b"/"
    return re.compile(regex).fullmatch


def choose_filters(seed, rng):
    index = seed - FIRST_SEED
    if 0 <= index < len(FILTERS):
        return FILTERS[index]
    pool = ["**", "src/**", "**/*.txt", "src/*", "**/cache", "private",
            "**/.*", "**/???", "**/*b*", "[x]*", "*/nested/**", "**/deep/*",
            "a*", "**/é", "src/**/keep.txt", "src/**/deep/**", "**/*.tmp"]
    return rng.sample(pool, rng.randrange(4)), rng.sample(pool[1:], rng.randrange(4))


def model(rng):
    """Build two abstract trees without asking the implementation or walking a disk."""
    before, after = {}, {}
    for label in ROOTS:
        tree = {
            "src": ("dir", 0o750, None),
            "src/nested": ("dir", 0o755, None),
            "src/nested/deep": ("dir", 0o755, None),
            "src/nested/deep/keep.txt": ("file", 0o600, b"old"),
            "src/cache": ("dir", 0o755, None),
            "src/cache/leak.txt": ("file", 0o600, b"cache"),
            "private": ("dir", 0o700, None),
            "private/secret.txt": ("file", 0o600, b"hidden"),
            "a\nb": ("file", 0o644, b""),
            "é": ("file", 0o600, b"two bytes in path"),
            "[x].txt": ("file", 0o640, b"\x00" * 65537),
            "q.txt": ("file", 0o644, b"mode only"),
            "gone.txt": ("file", 0o600, b"removed"),
            "becomes-dir": ("file", 0o644, b""),
            "cycle": ("symlink", 0o777, "."),
            "link": ("symlink", 0o777, "src"),
            "outside": ("symlink", 0o777, "../sibling"),
            "src/dangling": ("symlink", 0o777, 'missing\n"\\é'),
        }
        changed = dict(tree)
        del changed["gone.txt"]
        changed.update({
            "src": ("dir", 0o755, None),
            "src/nested/deep/keep.txt": ("file", 0o600, b"new"),
            "q.txt": ("file", 0o750, b"mode only"),
            "becomes-dir": ("dir", 0o700, None),
            "becomes-dir/new.txt": ("file", 0o640, label.encode()),
            "link": ("symlink", 0o777, "src/nested"),
            "added.txt": ("file", 0o644, b"hello"),
        })
        # Extra names include literal glob syntax, JSON control bytes and a Unicode
        # line separator. Only byte LF delimits NDJSON records.
        for i in range(24):
            parent = rng.choice(["", "src/", "src/nested/", "src/cache/", "private/"])
            stem = rng.choice(["[x]", ".dot", "é", 'a"b', "a\\b", "a\tb", "a b",
                               "\u2028", "\x01", "雪", "*?", "z", "-"])
            name = parent + stem + str(i) + rng.choice(["", ".txt", ".tmp"])
            payload = bytes(rng.randrange(256) for _ in range(rng.randrange(32)))
            entry = ("file", rng.choice([0o600, 0o644, 0o750]), payload)
            action = rng.choice(["add", "remove", "edit", "replace", "keep"])
            if action != "add":
                tree[name] = entry
            if action == "edit":
                changed[name] = ("file", entry[1], payload + b"\x00")
            elif action == "replace":
                changed[name] = ("symlink", 0o777, "../missing")
            elif action != "remove":
                changed[name] = entry
        before.update({(label, path): value for path, value in tree.items()})
        after.update({(label, path): value for path, value in changed.items()})
    return before, after


def materialize(base, tree, includes, excludes):
    for label in (*ROOTS, "sibling"):
        (base / label).mkdir(parents=True)
    (base / "sibling" / "must-not-appear.txt").write_bytes(b"fixture")
    allow = list(map(compile_glob, includes))
    deny = list(map(compile_glob, excludes))
    expected = {}
    for key, (kind, mode, value) in sorted(tree.items()):
        label, path = key
        item = base / label / path
        fields = {"kind": kind, "mode": format(mode, "04o")}
        if kind == "dir":
            item.mkdir()
        elif kind == "file":
            item.write_bytes(value)
            fields.update(size=len(value), sha256=hashlib.sha256(value).hexdigest())
        else:
            item.symlink_to(value)
            fields.update(target=value)
        if kind != "symlink":
            item.chmod(mode)
        full = path.encode() + b"/"
        ancestors = [full[:i + 1] for i, byte in enumerate(full) if byte == ord("/")]
        if any(match(prefix) for prefix in ancestors for match in deny):
            continue
        if not allow or any(match(full) for match in allow):
            expected[key] = fields
    return expected


def changes(old, new):
    for root, path in sorted(old.keys() | new.keys()):
        before = old.get((root, path))
        after = new.get((root, path))
        if before == after:
            continue
        if before is None:
            event = "added"
        elif after is None:
            event = "removed"
        elif before["kind"] != after["kind"]:
            event = "replaced"
        else:
            event = "modified"
        yield dict(root=root, path=path, event=event, before=before, after=after)


def check(actual, expected, where):
    # Compare required fields. Additional schema fields are permitted.
    if isinstance(expected, dict) and isinstance(actual, dict):
        for field, value in expected.items():
            if field not in actual:
                raise AssertionError(f"{where}: missing {field!r} in {actual!r}")
            check(actual[field], value, f"{where}.{field}")
    elif type(actual) is not type(expected) or actual != expected:
        raise AssertionError(f"{where}: got {actual!r}, expected {expected!r}")


def verify(raw, expected, where, header=False):
    if raw and not raw.endswith(b"\n"):
        raise AssertionError(f"{where}: missing terminal LF")
    rows = [json.loads(line.decode()) for line in raw.split(b"\n")[:-1]]
    if header and (not rows or not isinstance(rows.pop(0), dict)):
        raise AssertionError(f"{where}: missing snapshot header")
    for i, (actual, wanted) in enumerate(zip(rows, expected), 1):
        location = f" ({wanted['root']}, {wanted['path']!r})" if "root" in wanted else ""
        check(actual, wanted, f"{where} row {i}{location}")
    check(len(rows), len(expected), f"{where} row count")


def run_case(binary, seed, base):
    rng = random.Random(seed)
    includes, excludes = choose_filters(seed, rng)

    calls = 0

    def run(*args, code=0):
        nonlocal calls
        calls += 1
        result = subprocess.run([binary, *args], cwd=base, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=5)
        if result.returncode != code:
            raise AssertionError(f"{args}: exit {result.returncode}, expected {code}, "
                                 f"stderr {result.stderr!r}")
        return result.stdout

    def roots(name, labels):
        return [arg for label in labels for arg in ("--root", f"{label}={name}/{label}")]

    snapshots = {}
    for name, tree in zip(("before", "after"), model(rng)):
        expected = materialize(base / name, tree, includes, excludes)
        args = ["snapshot", *roots(name, ROOTS)]
        for option, patterns in (("--include", includes), ("--exclude", excludes)):
            for pattern in patterns:
                args += [option, pattern]
        raw = run(*args)
        if name == "before" and raw != run(*args):
            raise AssertionError(f"unstable snapshot bytes for {args!r}")
        records = [dict(root=root, path=path, **fields)
                   for (root, path), fields in expected.items()]
        verify(raw, records, f"{name} include={includes} exclude={excludes}", header=True)
        (base / f"{name}.ndjson").write_bytes(raw)
        verify(run("verify", f"{name}.ndjson"),
               [dict(schema="pathquill.verify.v1", valid=True, entries=len(records))],
               f"verify {name}")
        snapshots[name] = expected
    for left, right in (("before", "after"), ("after", "before"), ("before", "before")):
        events = list(changes(snapshots[left], snapshots[right]))
        paths = (left + ".ndjson", right + ".ndjson")
        code = int(bool(events))
        raw = run("diff", *paths)
        verify(raw, events, f"{left} -> {right}")
        # Rebind the saved labels in reverse order without resupplying any filters.
        # The live check and exit-sensitive diff must keep the same event bytes.
        if run("check", paths[0], *roots(right, reversed(ROOTS)), code=code) != raw:
            raise AssertionError(f"check disagrees with diff for {left} -> {right}")
        if run("diff", "--check", *paths, code=code) != raw:
            raise AssertionError(f"diff --check changed output for {left} -> {right}")
    return calls


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(f"usage: {sys.argv[0]} ./pathquill [seed]")
    binary = Path(sys.argv[1]).resolve(strict=True)
    seeds = [int(sys.argv[2], 0)] if len(sys.argv) == 3 else range(FIRST_SEED, FIRST_SEED + 32)
    calls = 0
    for seed in seeds:
        try:
            with tempfile.TemporaryDirectory(prefix="pathquill-oracle-") as tmp:
                calls += run_case(binary, seed, Path(tmp))
        except Exception:
            print(f"Reproduce with python3 tests/oracle.py {binary} {seed:#x}", file=sys.stderr)
            raise
    print(f"PASS: {len(seeds)} differential cases ({calls} CLI invocations)")


if __name__ == "__main__":
    main()

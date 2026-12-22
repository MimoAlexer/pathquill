"""Metadata-only duplicate group oracle. Run python3 tests/duplicates.py ./pathquill -v."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "empty", "omega", "zulu")
LIMIT = (1 << 64) - 1
BIG = (1 << 63) - 1
SEED = 0xD0C0
ONLY = ("odd/**", "src/**")
OMIT = ("**/hidden", "odd/?.dat")


def line(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def location(key):
    root, path = key
    try:
        return dict(root=root, path=path.decode())
    except UnicodeDecodeError:
        return dict(root=root, path=None, path_hex=path.hex())


def file(data, mode="0644", size=None):
    # Optional synthetic size allows 64-bit arithmetic and independent checks
    # of the two signature fields, without creating any large payloads.
    return dict(kind="file", mode=mode, size=len(data) if size is None else size,
                sha256=hashlib.sha256(data).hexdigest())


def seal(tree, *, roots=ROOTS, include=("**/*.dat", "named/**"),
         exclude=("**/capture-skip",), duplicate=False):
    rows = [line(dict(**location(key), **tree[key])) for key in sorted(tree)]
    if duplicate:
        rows.append(rows[-1])
    body = b"".join(rows)
    header = dict(schema="pathquill.snapshot.v1", roots=roots, include=include,
                  exclude=exclude, entries=len(rows))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def fixed():
    # Captures do not contain inode IDs. Two aliases with identical metadata
    # count as separate file paths, unlike the symlink pointing to one of them.
    same = file(b"alpha")
    return {
        ("alpha", b"named"): dict(kind="dir", mode="0755"),
        ("alpha", b"named/alias"): same,
        ("alpha", b"named/original"): same,
        ("alpha", b"named/link"): dict(kind="symlink", mode="0777", target="original"),
        ("alpha", b"named/pipe"): dict(kind="fifo", mode="0600"),
        ("alpha", b"named/sock"): dict(kind="socket", mode="0600"),
        ("alpha", b"named/disk"): dict(kind="block", mode="0600"),
        ("alpha", b"named/tty"): dict(kind="char", mode="0600"),
        ("alpha", b"odd/\x80.dat"): file(b"alpha", "0700"),
        ("alpha", "odd/é.dat".encode()): file(b"alpha", "0600"),
        ("alpha", b"same-size.dat"): file(b"bravo"),
        ("alpha", b"src/hidden/also.dat"): file(b"rare"),
        ("alpha", b'quote\n"\\\t.dat'): file(b"xy"),
        ("alpha", b"zero.dat"): file(b""),
        ("omega", b"odd/\x80.dat"): same,
        ("omega", b"src/only.dat"): file(b"rare", "0755"),
        ("omega", b"zero.dat"): file(b""),
        ("omega", b"single.dat"): file(b"standalone"),
        ("zulu", b"raw-\xff.dat"): file(b"xy", "0400"),
        # Synthetic metadata can claim the same digest at a different size.
        ("zulu", b"different-size.dat"): file(b"alpha", size=6),
    }


def generated(seed):
    rng = random.Random(seed)
    tree = {}
    for root in ("alpha", "omega", "zulu"):
        for i in range(24):
            directory = rng.choice((b"", b"src/", b"src/hidden/", b"odd/", b".cache/"))
            prefix = rng.choice((b".", b"\xff", b"\x02", b"\n", b'"', "雪".encode()))
            name = directory + prefix + str(i).encode() + b".dat"
            value = rng.choice((b"", b"repeated", b"a", b"b", b"\0\1", bytes([i]),
                                f"{root}:{i}".encode()))
            tree[root, name] = file(value, rng.choice(("0600", "0644", "0750")))
            if rng.randrange(9) == 0:
                tree[root, name] = dict(kind="symlink", mode="0777", target=None, target_hex="ff")
    return tree


def match(pattern):
    segments = []
    for part in pattern.encode().split(b"/"):
        if part == b"**":
            segments.append(b"(?:[^/]+/)*")
        else:
            segments.append(re.escape(part).replace(rb"\*", b"[^/]*").replace(rb"\?", b"[^/]") + b"/")
    return re.compile(b"".join(segments)).fullmatch


def expected(tree, labels=(), only=(), omit=(), low=1, high=LIMIT):
    allows, denies = list(map(match, only)), list(map(match, omit))
    files = {}
    for key, row in sorted(tree.items()):
        root, name = key
        if row["kind"] != "file" or (labels and root not in labels):
            continue
        path = name + b"/"
        if allows and not any(rule(path) for rule in allows):
            continue
        ancestors = (path[:i + 1] for i, c in enumerate(path) if c == ord("/"))
        if any(rule(parent) for parent in ancestors for rule in denies):
            continue
        if low <= row["size"] <= high:
            files[key] = row["size"], row["sha256"]

    frequencies = Counter(files.values())
    duplicates = [dict(schema="pathquill.duplicate.v1", **location(key), size=sig[0],
                       sha256=sig[1], copies=frequencies[sig])
                  for key, sig in files.items() if frequencies[sig] > 1]
    # Compute excess costs by subtracting one logical copy of each signature,
    # including singletons. Python integers allow sums beyond the wire range.
    total = sum(size for size, digest in files.values())
    summary = dict(schema="pathquill.duplicates.v1", files=len(files), bytes=total,
                   groups=sum(n > 1 for n in frequencies.values()), duplicate_paths=len(duplicates),
                   extra_paths=len(files) - len(frequencies),
                   extra_bytes=total - sum(size for size, digest in frequencies))
    return duplicates, summary


class Duplicates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-duplicates-")
        cls.addClassCleanup(sandbox.cleanup)
        cls.base = Path(sandbox.name)
        near = {("alpha", b"one.dat"): file(b"huge", size=BIG),
                ("omega", b"two.dat"): file(b"huge", size=BIG),
                ("zulu", b"last.dat"): file(b"x")}
        over = {**near, ("zulu", b"extra.dat"): file(b"y")}
        large_group = {("alpha", f"{i}.dat".encode()): file(b"large", size=BIG) for i in range(4)}
        cls.trees = {"fixed": fixed(), "empty": {}, "near": near, "over": over,
                     "large": large_group}
        for name, tree in cls.trees.items():
            (cls.base / name).write_bytes(seal(tree))
        profile = dict(schema="pathquill.filters.v1", include=ONLY, exclude=OMIT)
        (cls.base / "selection.json").write_bytes(line(profile))
        (cls.base / "donor").write_bytes(seal({}, roots=["other"], include=ONLY, exclude=OMIT))

    def invoke(self, args, status=2, output=b""):
        with self.subTest(args=args):
            p = subprocess.run([CLI, "duplicates", *args], cwd=self.base, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            self.assertEqual(p.returncode, status, (args, p.stderr[:300], p.stdout[:160]))
            if status == 2:
                self.assertTrue(p.stderr)
            if p.stdout != output:
                i = next((i for i, (a, b) in enumerate(zip(p.stdout, output)) if a != b),
                         min(len(p.stdout), len(output)))
                sample = slice(max(0, i - 80), i + 180)
                self.fail(f"byte {i}: got {p.stdout[sample]!r}, expected {output[sample]!r}")

    def query(self, name="fixed", defaults=False, profile=None, **kwargs):
        options = [("--label", root) for root in kwargs.get("labels", ())]
        if profile:
            options.append(("--filters-from", profile))
            kwargs.update(only=ONLY, omit=OMIT)
        else:
            for key, flag in (("only", "--only"), ("omit", "--omit")):
                options.extend((flag, item) for item in kwargs.get(key, ()))
        for key, flag in (("low", "--min-bytes"), ("high", "--max-bytes")):
            if key in kwargs:
                options.append((flag, str(kwargs[key])))
        rows, totals = expected(self.trees[name], **kwargs)
        for summary in (False, True):
            args = [name]
            if summary:
                args.append("--summary")
            for option in (reversed(options) if summary else options):
                args.extend(option)
            overflow = summary and totals["bytes"] > LIMIT
            output = line(totals) if summary else b"".join(map(line, rows))
            self.invoke([*args, "--check"], 2 if overflow else int(bool(rows)), b"" if overflow else output)
            if defaults:
                self.invoke(args, 2 if overflow else 0, b"" if overflow else output)

    def test_global_groups_aliases_special_kinds_and_empty(self):
        rows, totals = expected(self.trees["fixed"])
        self.assertEqual([totals[k] for k in ("files", "bytes", "groups", "duplicate_paths",
                                             "extra_paths", "extra_bytes")], [12, 58, 3, 9, 6, 26])
        self.assertEqual(Counter(r["copies"] for r in rows), {5: 5, 2: 4})
        self.query(defaults=True)
        self.query("empty", defaults=True)
        self.query(labels=("empty",))
        self.query(labels=("zulu",))
        self.query(only=("not-present",))

    def test_selection_happens_before_grouping(self):
        self.query(labels=("omega", "alpha"), only=ONLY)
        self.query(labels=("omega", "empty", "alpha"), only=ONLY, omit=OMIT)
        self.query(only=("src/**",), omit=("**/hidden",), defaults=True)
        self.query(only=("named/**",))
        self.query(only=("odd/?.dat",))
        self.query(omit=("odd", "named"))
        self.query(profile="selection.json", labels=("alpha", "omega"))
        self.query(profile="donor", labels=("omega", "alpha"))

    def test_inclusive_bounds_and_explicit_empty_files(self):
        for options in (dict(low=0), dict(low=0, high=0), dict(low=0, high=1),
                        dict(low=2, high=2), dict(low=4, high=5), dict(low=5, high=5),
                        dict(low=6), dict(low=BIG + 1, high=LIMIT), dict(low=LIMIT)):
            self.query(**options)

    def test_uint64_summary_overflow_does_not_break_detail(self):
        self.assertEqual(expected(self.trees["near"])[1]["bytes"], LIMIT)
        self.query("near")
        self.query("near", low=BIG, high=BIG)
        self.query("over", defaults=True)
        self.query("over", omit=("extra.dat",))
        self.query("large", defaults=True)
        self.query("large", high=BIG - 1)

    def test_seeded_size_digest_and_scope_combinations(self):
        for seed in range(SEED, SEED + 12):
            with self.subTest(seed=hex(seed)):
                name = f"fixture-{seed}"
                self.trees[name] = generated(seed)
                (self.base / name).write_bytes(seal(self.trees[name]))
                self.query(name)
                self.query(name, labels=("zulu", "alpha"), only=("src/**", "odd/**"),
                           omit=("**/hidden",), low=seed % 3, high=(2 if seed % 2 else 8))

    def test_malformed_inputs_do_not_leak_earlier_matches(self):
        tree = self.trees["fixed"]
        raw = seal(tree)
        prefix, tail, _ = raw.rsplit(b"\n", 2)
        changed = dict(json.loads(tail), mode="0711")
        self.assertNotEqual(line(changed), tail + b"\n")
        invalid = {
            "bad-seal": prefix + b"\n" + line(changed),
            "duplicate-key": seal(tree, duplicate=True),
            "truncated": raw[:-1],
            "oversized": seal({**tree, ("zulu", b"zz.dat"): file(b"impossible", size=BIG + 1)}),
        }
        for name, data in invalid.items():
            (self.base / name).write_bytes(data)
            for options in ((), ("--summary", "--check"), ("--label", "empty"),
                            ("--only", "no-results", "--check")):
                self.invoke([name, *options])

    def test_invalid_ranges_labels_and_patterns(self):
        for args in (
            (), ("fixed", "near"), ("fixed", "--label", "unknown"),
            ("fixed", "--label", "alpha", "--label", "unknown"),
            ("fixed", "--only", "a**b"), ("fixed", "--omit", "../outside"),
            ("fixed", "--filters-from", "selection.json", "--only", "odd/**"),
            ("fixed", "--filters-from", "donor", "--omit", "odd"),
            ("fixed", "--min-bytes", "-1"), ("fixed", "--max-bytes", "0"),
            ("fixed", "--min-bytes", "5", "--max-bytes", "4"),
            ("fixed", "--min-bytes", str(LIMIT + 1)),
            ("fixed", "--max-bytes", str(LIMIT + 1)),
            ("fixed", "--max-bytes", "4K"), ("fixed", "--kind", "file"),
            ("fixed", "--largest", "1"),
        ):
            self.invoke(list(args))


if __name__ == "__main__":
    unittest.main()

"""Independent metadata-only growth checks. Run python3 tests/growth.py ./pathquill -v."""

from collections import defaultdict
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
ROOTS = ("alpha", "empty", "zulu")
MAX_FILE = (1 << 63) - 1
MAX_BYTES = (1 << 64) - 1
SEED = 0x6120
ALLOW = ("a/**", "old/**", "type/**")
DENY = ("a/dir", "old/no-match")
DIR = dict(kind="dir", mode="0750")
LINK = dict(kind="symlink", mode="0777", target="other.bin")


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def location(root, path):
    try:
        return dict(root=root, path=path.decode())
    except UnicodeDecodeError:
        return dict(root=root, path=None, path_hex=path.hex())


def file(size, value="payload", mode="0640"):
    # Synthetic metadata, including sizes too large to materialize in a test.
    token = f"{value}:{size}".encode()
    return dict(kind="file", mode=mode, size=size, sha256=hashlib.sha256(token).hexdigest())


def seal(tree, roots=ROOTS, include=("**/*.bin",), exclude=("**/capture-skip",)):
    header = dict(schema="pathquill.snapshot.v1", roots=roots, include=include, exclude=exclude,
                  entries=len(tree))
    body = b"".join(line(dict(**location(*key), **tree[key])) for key in sorted(tree))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def fixed():
    # Paths at depth one sort both before and after their deeper siblings.
    # Parent directories are mostly absent under the sparse capture policy.
    pairs = {
        b"top.bin": (file(4), file(9)),
        b"mode.bin": (file(3), file(3, mode="0755")),
        b"zero.bin": (file(0), file(0)),
        b"a/aa.bin": (file(2), file(11)),
        b"a/dir/a.bin": (file(0), file(4)),
        b"a/dir/further/a.bin": (file(6), file(1)),
        b"a/dir/z.bin": (file(5), file(5)),
        b"a/unchanged.bin": (file(10), file(10)),
        b"a/z.bin": (file(7), file(3)),
        b"old/file.bin": (file(12), None),
        b"new/file.bin": (None, file(12)),
        b"balanced/one.bin": (file(11), None),
        b"balanced/two.bin": (None, file(5)),
        b"balanced/three.bin": (None, file(6)),
        b"same/edit.bin": (file(8, "left"), file(8, "right")),
        b"same/empty.bin": (None, file(0)),
        b"change/link.bin": (file(15), LINK),
        b"change/dir.bin": (DIR, file(3)),
        b"type/x.bin": (file(6), DIR),
        b"type/x.bin/child.bin": (None, file(8)),
        b"\x01odd/early.bin": (file(1), file(6)),
        b"\xffraw/shrink.bin": (file(7), file(2)),
        b'line\n"\\/rise.bin': (file(1), file(6)),
        "雪/deep/a.bin".encode(): (file(9), file(4)),
    }
    before = {("alpha", path): a for path, (a, _) in pairs.items() if a is not None}
    after = {("alpha", path): b for path, (_, b) in pairs.items() if b is not None}
    before["zulu", b"a/z.bin"] = file(13)
    after["zulu", b"a/z.bin"] = file(1)
    before["zulu", b"root.bin"] = file(7)
    after["zulu", b"root.bin"] = file(12)
    return before, after


def arithmetic():
    def enormous(parent):
        return {("alpha", parent + f"/{i}.bin".encode()): file(n)
                for i, n in enumerate((MAX_FILE, MAX_FILE, 1))}
    stable = {("alpha", b"steady/excess.bin"): file(MAX_FILE)}
    before = {**stable, **enormous(b"drop")}
    after = {**stable, **enormous(b"rise")}
    overflow = {**before, ("alpha", b"drop/z.bin"): file(1)}
    return before, after, overflow


def generated(seed):
    rng = random.Random(seed)
    a, b = {}, {}
    folders = (b"", b"a/", b"a/dir/", b"a/dir/further/", b"a/q/", b"old/", b"type/",
               b"\x80/", b"\xff/sub/", b"line\n/", "雪/".encode(), b".hidden/")
    for i in range(60):
        key = (rng.choice(("alpha", "zulu")), rng.choice(folders) + f"{i}.bin".encode())
        options = (None, file(0), file(3), file(9), file(rng.randrange(20)), DIR, LINK)
        old = rng.choice(options)
        new = old if rng.randrange(4) == 0 else rng.choice(options)
        if old is not None:
            a[key] = old
        if new is not None:
            b[key] = new
    return a, b


def glob(pattern):
    expression = b""
    for part in pattern.encode().split(b"/"):
        expression += (b"(?:[^/]+/)*" if part == b"**" else
                       re.escape(part).replace(rb"\*", b"[^/]*").replace(rb"\?", b"[^/]") + b"/")
    return re.compile(expression).fullmatch


def oracle(before, after, depth=1, largest=None, minimum=1, direction=None,
           labels=(), only=(), omit=()):
    allow, deny = list(map(glob, only)), list(map(glob, omit))
    sizes = defaultdict(lambda: [[], []])
    for side, inventory in enumerate((before, after)):
        for (root, path), entry in inventory.items():
            if entry["kind"] != "file" or (labels and root not in labels):
                continue
            key = path + b"/"
            if allow and not any(rule(key) for rule in allow):
                continue
            prefixes = (key[:i + 1] for i, ch in enumerate(key) if ch == ord("/"))
            if any(rule(prefix) for prefix in prefixes for rule in deny):
                continue
            folder = b"/".join(path.split(b"/")[:-1][:depth]) or b"."
            sizes[root, folder][side].append(entry["size"])
    rows = []
    for (root, folder), (a, b) in sorted(sizes.items()):
        old, new = sum(a), sum(b)
        if max(old, new) > MAX_BYTES:
            raise OverflowError((root, folder))
        delta = new - old
        if abs(delta) < minimum:
            continue
        if direction and direction != ("increase" if delta > 0 else "decrease"):
            continue
        rows.append(dict(schema="pathquill.growth.v1", **location(root, folder), depth=depth,
                         files_before=len(a), files_after=len(b), bytes_before=old,
                         bytes_after=new, bytes_delta=delta))
    if largest is not None:
        rows = sorted(rows, key=lambda row: -abs(row["bytes_delta"]))[:largest]
    return rows


class Growth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-growth-")
        cls.addClassCleanup(sandbox.cleanup)
        cls.base = Path(sandbox.name)
        before, after = fixed()
        left, right, over = arithmetic()
        deep = {("alpha", b"d/" * 512 + b"f.bin"): file(1)}
        cls.inputs = {"a": before, "b": after, "none": {}, "deep": deep,
                      "left": left, "right": right, "over": over}
        for name, tree in cls.inputs.items():
            (cls.base / name).write_bytes(seal(tree))
        (cls.base / "profile.json").write_bytes(line(dict(schema="pathquill.filters.v1",
                                                           include=ALLOW, exclude=DENY)))
        (cls.base / "donor").write_bytes(seal({}, roots=["unrelated"], include=ALLOW, exclude=DENY))

    def invoke(self, args, status=2, expected=b""):
        with self.subTest(args=args):
            p = subprocess.run([CLI, "growth", *args], cwd=self.base, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            self.assertEqual(p.returncode, status, (p.stderr[:300], p.stdout[:100]))
            if status == 2:
                self.assertTrue(p.stderr)
            if p.stdout != expected:
                i = next((i for i, (a, b) in enumerate(zip(p.stdout, expected)) if a != b),
                         min(len(p.stdout), len(expected)))
                part = slice(max(0, i - 100), i + 180)
                self.fail(f"byte {i}: got {p.stdout[part]!r}, expected {expected[part]!r}")

    def query(self, left="a", right="b", default=False, source=None, **options):
        flags = [("--label", label) for label in options.get("labels", ())]
        if source:
            flags.append(("--filters-from", source))
            options.update(only=ALLOW, omit=DENY)
        else:
            for key, flag in (("only", "--only"), ("omit", "--omit")):
                flags.extend((flag, value) for value in options.get(key, ()))
        for key, flag in (("depth", "--depth"), ("minimum", "--min-bytes"),
                          ("direction", "--direction"), ("largest", "--largest")):
            if key in options:
                flags.append((flag, str(options[key])))
        try:
            rows = oracle(self.inputs[left], self.inputs[right], **options)
        except OverflowError:
            rows = None
        for check in ((True, False) if default else (True,)):
            args = ["--check"] if check else []
            for group in (reversed(flags) if check else flags):
                args.extend(group)
            code = 2 if rows is None else int(check and bool(rows))
            self.invoke([*args, left, right], code, b"".join(map(line, rows or ())))

    def test_each_file_belongs_to_one_bucket_at_the_requested_depth(self):
        before, after = fixed()
        for depth, path, counts in (
            (1, ".", (3, 3, 7, 12, 5)), (1, "a", (6, 6, 30, 34, 4)),
            (2, "a", (3, 3, 19, 24, 5)), (2, "a/dir", (3, 3, 11, 10, -1)),
            (3, "a/dir", (2, 2, 5, 9, 4)), (3, "a/dir/further", (1, 1, 6, 1, -5)),
        ):
            row = next(row for row in oracle(before, after, depth)
                       if row["root"] == "alpha" and row["path"] == path)
            self.assertEqual(tuple(row[k] for k in ("files_before", "files_after", "bytes_before",
                                                    "bytes_after", "bytes_delta")), counts)
        self.query(default=True)
        for depth in (0, 1, 2, 3, 512):
            self.query(depth=depth)
        self.query("none", "deep", depth=512)
        self.query("deep", "none", depth=511)

    def test_signed_magnitude_cutoffs_ties_and_empty_changes(self):
        for n in (1, 2, 3, 5, 8, 1_000_000):
            self.query(largest=n, depth=2)
        self.query("b", "a", direction="decrease", largest=3, minimum=5)
        self.query(direction="increase", largest=5, minimum=5)
        self.query(minimum=12)
        self.query(minimum=13, default=True)
        self.query("a", "a", default=True)
        self.query(only=("balanced/**", "same/**"), default=True)
        self.query(only=("old/**", "new/**"), depth=0)
        self.query(labels=("empty",))

    def test_filters_apply_to_full_file_paths_before_bucketing(self):
        self.query(labels=("zulu", "alpha"), only=ALLOW, omit=DENY, depth=2)
        for source in ("profile.json", "donor"):
            self.query(source=source, labels=("alpha", "zulu"), depth=2, default=True)
        self.query(only=("**/a.bin", "**/z.bin"), omit=("a/dir", "雪"), largest=2)
        self.query(only=("????/shrink.bin",), labels=("alpha",))
        self.query(only=("a/**",), omit=("a",), default=True)
        self.query(only=("type/**", "change/**"), depth=3)
        self.query(only=("**/*.bin",), omit=("a/dir/**",), direction="decrease")

    def test_uint64_limit_applies_per_side_and_bucket(self):
        self.query("left", "right", default=True, minimum=MAX_BYTES)
        self.query("right", "left", largest=1, minimum=MAX_BYTES)
        self.query("left", "right", depth=0, default=True)  # Equal totals still overflow.
        self.query("left", "right", depth=0, only=("drop/**",))
        self.query("over", "none", direction="increase", largest=1, default=True)
        self.query("none", "over", direction="decrease", largest=1)
        self.query("over", "over", depth=1)
        self.query("over", "none", omit=("drop/z.bin",))
        self.query("over", "none", labels=("empty",))

    def test_seeded_interleaving_selection_and_ranking(self):
        for seed in range(SEED, SEED + 16):
            with self.subTest(seed=hex(seed)):
                a, b = generated(seed)
                self.inputs.update(x=a, y=b)
                (self.base / "x").write_bytes(seal(a))
                (self.base / "y").write_bytes(seal(b))
                self.query("x", "y", depth=seed % 5)
                self.query("x", "y", depth=seed % 4, largest=1 + seed % 7,
                           minimum=1 + seed % 6, direction=("increase", "decrease")[seed % 2],
                           labels=("alpha", "zulu"), only=("a/**", "odd/**", "old/**", "type/**"),
                           omit=("a/dir", "type/1*.bin"))
                self.query("y", "x", depth=2, largest=3)

    def test_invalid_tail_or_policy_mismatch_never_leaks_a_bucket(self):
        b = self.inputs["b"]
        raw = seal(b)
        prefix, tail, _ = raw.rsplit(b"\n", 2)
        changed = line(dict(json.loads(tail), mode="0701"))
        self.assertNotEqual(changed, tail + b"\n")
        bad = {
            "corrupt": prefix + b"\n" + changed,
            "truncated": raw[:-1],
            "labels": seal(b, roots=("alpha", "other", "zulu")),
            "filters": seal(b, exclude=()),
        }
        for name, content in bad.items():
            (self.base / name).write_bytes(content)
            for options in ((), ("--check", "--largest", "1"), ("--only", "unmatched"),
                            ("--label", "empty", "--check")):
                self.invoke([*options, "a", name])
            self.invoke(["--label", "alpha", name, "a"])

    def test_invalid_arguments(self):
        for args in (
            (), ("a",), ("a", "b", "a"), ("a", "b", "--summary"),
            ("--depth", "-1", "a", "b"), ("--depth", "513", "a", "b"),
            ("--depth", "1", "--depth", "2", "a", "b"),
            ("--largest", "0", "a", "b"), ("--largest", "1000001", "a", "b"),
            ("--min-bytes", "0", "a", "b"), ("--min-bytes", str(MAX_BYTES + 1), "a", "b"),
            ("--direction", "up", "a", "b"), ("--direction", "both", "a", "b"),
            ("--label", "missing", "a", "b"), ("--only", "ab**", "a", "b"),
            ("--filters-from", "profile.json", "--omit", "x", "a", "b"),
            ("--filters-from", "donor", "--only", "*", "a", "b"),
        ):
            self.invoke(list(args))


if __name__ == "__main__":
    unittest.main()

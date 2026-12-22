"""Synthetic metadata only. Run python3 tests/inventory.py ./pathquill."""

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
ROOTS = ("alpha", "empty", "large", "zulu")
KINDS = ("file", "dir", "symlink", "fifo", "socket", "block", "char")
MAX_FILE = (1 << 63) - 1
MAX_FILTER = (1 << 64) - 1
SEED = 0x19A


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def raw(name, data):
    try:
        return {name: data.decode("utf-8")}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": data.hex()}


def entry(kind, value=None):
    modes = {"dir": "0755", "file": "0644", "symlink": "0777"}
    fields = dict(kind=kind, mode=modes.get(kind, "0600"))
    if kind == "file":
        # Metadata fixtures need only a valid digest. Reuse it on ties to check
        # that rows and bytes are counted per path, not per distinct digest.
        fields.update(size=value, sha256=hashlib.sha256(str(value).encode()).hexdigest())
    elif kind == "symlink":
        fields.update(raw("target", value))
    return fields


def inventory():
    return {
        ("alpha", b"src"): entry("dir"),
        ("alpha", b"src/private"): entry("dir"),
        ("alpha", b"src/private/keep.txt"): entry("file", 7),
        ("alpha", b"src/.dot.txt"): entry("file", 0),
        ("alpha", b"src/a.txt"): entry("file", 8),
        ("alpha", b"src/a.tmp"): entry("file", 8),
        ("alpha", "src/é.txt".encode()): entry("file", 8),
        ("alpha", b"src/\x80.txt"): entry("file", 8),
        ("alpha", b"src/\xff.txt"): entry("file", 8),
        ("alpha", b"src/link"): entry("symlink", b"missing-\xff"),
        ("alpha", b'quote\n"\\'): entry("symlink", "雪\n".encode()),
        ("alpha", b"pipe"): entry("fifo"),
        ("alpha", b"sock"): entry("socket"),
        ("alpha", b"disk"): entry("block"),
        ("alpha", b"tty"): entry("char"),
        ("large", b"ceiling"): entry("file", MAX_FILE),
        ("zulu", b".hidden.txt"): entry("file", 1),
        ("zulu", b"src"): entry("dir"),
        ("zulu", b"src/a.txt"): entry("file", 8),
        ("zulu", b"src/b.txt"): entry("file", 9),
        ("zulu", b"src/z.txt"): entry("file", 7),
    }


def ties():
    rng = random.Random(SEED)
    names = [b"a", b".", b"\x80", b"\xff", b"\n", "雪".encode(), b'"', b"\\"]
    result = {}
    for root in ("zulu", "alpha"):
        for i in range(75):
            name = rng.choice(names) + f"-{i}.txt".encode()
            result[root, name] = entry("file", rng.choice((0, 1, 2, 2, 2, 3)))
    return result


def records(tree):
    return [((root, path), dict(root=root, **raw("path", path), **fields))
            for (root, path), fields in sorted(tree.items())]


def seal(tree):
    body = b"".join(line(row) for _, row in records(tree))
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[], entries=len(tree))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def glob(pattern):
    # A synthetic trailing slash lets ** consume zero or more full segments.
    expr = b""
    for part in pattern.encode().split(b"/"):
        if part == b"**":
            expr += b"(?:[^/]+/)*"
        else:
            expr += re.escape(part).replace(rb"\*", b"[^/]*").replace(rb"\?", b"[^/]") + b"/"
    return re.compile(expr).fullmatch


def reference(tree, labels=(), only=(), omit=(), kinds=(), low=None, high=None,
              largest=None, summary=False):
    selected = sorted(set(labels or ROOTS))
    include, exclude = [glob(p) for p in only], [glob(p) for p in omit]
    result = []
    for (root, path), row in records(tree):
        if root not in selected or (kinds and row["kind"] not in kinds):
            continue
        key = path + b"/"
        if include and not any(match(key) for match in include):
            continue
        ancestors = (key[:i + 1] for i, ch in enumerate(key) if ch == ord("/"))
        if any(match(prefix) for prefix in ancestors for match in exclude):
            continue
        if low is not None or high is not None or largest is not None:
            if row["kind"] != "file":
                continue
            if low is not None and row["size"] < low:
                continue
            if high is not None and row["size"] > high:
                continue
        result.append(((root, path), row))
    if largest is not None:
        # Stable sort preserves the bytewise order of tied keys across roots.
        result = sorted(result, key=lambda item: -item[1]["size"])[:largest]
    if not summary:
        return [dict(schema="pathquill.entry.v1", **row) for _, row in result]
    totals = []
    for root in selected:
        items = [row for (label, _), row in result if label == root]
        counts = {kind + "s": sum(row["kind"] == kind for row in items) for kind in KINDS}
        totals.append(dict(schema="pathquill.inventory.v1", root=root, entries=len(items),
                           **counts, bytes=sum(row.get("size", 0) for row in items)))
    return totals


class Inspect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-inspect-")
        cls.addClassCleanup(sandbox.cleanup)
        cls.base = Path(sandbox.name)
        cls.fixtures = {"fixed": inventory(), "ties": ties(), "nothing": {}}
        for name, tree in cls.fixtures.items():
            (cls.base / name).write_bytes(seal(tree))
        # Preserve valid JSON, count and ordering. Only the final row changes.
        prefix, tail, _ = seal(cls.fixtures["fixed"]).rsplit(b"\n", 2)
        altered = tail.replace(b'"0644"', b'"0645"')
        if altered == tail:
            raise AssertionError("expected the final row to be a regular file")
        (cls.base / "bad").write_bytes(prefix + b"\n" + altered + b"\n")

    def invoke(self, *args, status=0):
        p = subprocess.run([CLI, "inspect", *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, status, (args, p.stderr, p.stdout[:200]))
        if status:
            self.assertTrue(p.stderr, args)
            self.assertEqual(p.stdout, b"", args)
        return p.stdout

    def query(self, name="fixed", reverse=False, **selection):
        options = []
        for key, flag in (("labels", "--label"), ("only", "--only"),
                          ("omit", "--omit"), ("kinds", "--kind")):
            options.extend((flag, item) for item in selection.get(key, ()))
        for key, flag in (("low", "--min-bytes"), ("high", "--max-bytes"), ("largest", "--largest")):
            if key in selection:
                options.append((flag, str(selection[key])))
        if selection.get("summary"):
            options.append(("--summary",))
        if reverse:
            options.reverse()
        flags = [arg for option in options for arg in option]
        with self.subTest(name=name, flags=flags):
            expected = reference(self.fixtures[name], **selection)
            actual = self.invoke(name, *flags)
            self.assertEqual(actual, b"".join(map(line, expected)))

    def test_default_all_kinds_and_unpopulated_labels(self):
        self.query()
        self.query(summary=True)
        self.query("nothing")
        self.query("nothing", summary=True)
        for kind in KINDS:
            self.query(kinds=[kind])

    def test_unions_intersections_ancestor_omissions_and_option_order(self):
        for selection in (
            dict(labels=["zulu", "alpha"], only=["**/*.txt", "src/**"],
                 omit=["**/private", "**/*.tmp"], kinds=["file", "symlink"]),
            dict(labels=["empty", "alpha"], only=["src/?.txt", "src/??.txt"]),
            dict(only=["src"], omit=["src/link"]),
            dict(only=["**/keep.txt"], omit=["src/private"]),
            dict(only=["**/*.txt"], omit=["src"]),
            dict(only=["nothing-here"], labels=["zulu", "empty"]),
        ):
            self.query(**selection)
            self.query(**selection, summary=True, reverse=True)

    def test_inclusive_file_ranges_and_unsigned_limits(self):
        for bounds in (
            dict(low=0), dict(high=0), dict(low=7, high=7), dict(low=7, high=8),
            dict(low=8, high=8, kinds=["file"]), dict(low=MAX_FILE, high=MAX_FILE),
            dict(low=MAX_FILE + 1), dict(low=MAX_FILTER), dict(high=MAX_FILTER),
        ):
            self.query(**bounds)
            self.query(**bounds, summary=True, reverse=True)

    def test_global_top_n_and_tie_boundaries(self):
        for n in (1, 3, 5, 7, 8, 1_000_000):
            self.query(largest=n)
        self.query(largest=3, low=7, high=8, omit=["**/private"], only=["**/*.txt"],
                   kinds=["file"], labels=["zulu", "alpha"], reverse=True)
        self.query(largest=10, labels=["empty"])

    def test_seeded_tie_order_is_global(self):
        for n in (1, 7, 23, 74, 75, 76, 149, 150, 151):
            self.query("ties", largest=n, reverse=bool(n % 2), labels=["zulu", "alpha"])
        self.query("ties", largest=31, high=2, low=1, only=["??*.txt"])

    def test_invalid_usage(self):
        for args in (
            (), ("fixed", "ties"), ("fixed", "--label", "missing"),
            ("fixed", "--kind", "unknown"), ("fixed", "--only", "a**b"),
            ("fixed", "--omit", "/absolute"), ("fixed", "--largest", "0"),
            ("fixed", "--largest", "1000001"), ("fixed", "--largest", "1", "--summary"),
            ("fixed", "--min-bytes", "-1"), ("fixed", "--max-bytes", str(MAX_FILTER + 1)),
            ("fixed", "--min-bytes", "8", "--max-bytes", "7"),
            ("fixed", "--kind", "dir", "--min-bytes", "0"),
            ("fixed", "--max-bytes", "0", "--kind", "file", "--kind", "fifo"),
            ("fixed", "--kind", "symlink", "--largest", "5"),
            ("fixed", "--largest", "2", "--kind", "char", "--kind", "file"),
            ("fixed", "--kind", "file", "--kind", "block", "--largest", "2"),
            ("fixed", "--min-bytes"),
        ):
            with self.subTest(args=args):
                self.invoke(*args, status=2)

    def test_summary_overflow_and_exact_limit(self):
        data = {("alpha", b"ok"): entry("file", 5),
                ("large", b"a"): entry("file", MAX_FILE),
                ("large", b"b"): entry("file", MAX_FILE),
                ("large", b"c"): entry("file", 1)}
        target = self.base / "limit"
        target.write_bytes(seal(data))
        result = self.invoke("limit", "--summary")
        self.assertEqual(result, b"".join(map(line, reference(data, summary=True))))
        data["large", b"d"] = entry("file", 1)
        target.write_bytes(seal(data))
        self.invoke("limit", "--summary", status=2)
        self.assertEqual(result, self.invoke("limit", "--summary", "--omit", "d"))
        self.assertTrue(self.invoke("limit", "--summary", "--label", "alpha"))

    def test_sparse_capture_ancestor_omission(self):
        dataset = {("alpha", b"src/cache/a.txt"): entry("file", 1),
                   ("alpha", b"src/cache!/a.txt"): entry("file", 2)}
        body = b"".join(line(row) for _, row in records(dataset))
        header = dict(schema="pathquill.snapshot.v1", roots=ROOTS,
                      include=["**/*.txt"], exclude=[], entries=len(dataset))
        header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
        (self.base / "sparse").write_bytes(line(header) + body)
        result = self.invoke("sparse", "--omit", "**/cache", "--omit=**/cache",
                             "--label=alpha", "--label", "alpha")
        expected = reference(dataset, omit=["**/cache"])
        self.assertEqual(result, b"".join(map(line, expected)))

    def test_bad_final_row_is_never_partially_reported(self):
        for args in ((), ("--summary",), ("--largest", "1"), ("--only", "missing"),
                     ("--label", "empty", "--summary"), ("--largest", "2", "--omit", "**")):
            with self.subTest(args=args):
                self.invoke("bad", *args, status=2)


if __name__ == "__main__":
    unittest.main()

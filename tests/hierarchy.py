"""Snapshot hierarchy oracle. Run python3 tests/hierarchy.py ./pathquill."""

import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("A", "A0", "idle", "z")
INCLUDE = ("**/*.keep", "**/selected", "all/**", "q/?")
EXCLUDE = ("**/*.tmp", "**/skip", "blocked/?")
NON_DIRS = ("file", "symlink", "fifo", "socket", "block", "char")


def ancestors(path):
    # Build all component prefixes without relying on byte-interval tricks.
    parts = path.split(b"/")
    return [b"/".join(parts[:i]) for i in range(1, len(parts))]


def included(path):
    # Direct, independent interpretation of this fixture's include list.
    parent, _, name = path.rpartition(b"/")
    return (name.endswith(b".keep") or name == b"selected" or path == b"all"
            or path.startswith(b"all/") or (parent == b"q" and len(name) == 1))


def excluded(path):
    parent, _, name = path.rpartition(b"/")
    return (name.endswith(b".tmp") or name == b"skip"
            or (parent == b"blocked" and len(name) == 1))


def full_map(rows, filtered):
    """Return a validated full inventory or None, with no streaming state."""
    tree = {(root, path): kind for root, path, kind in rows}
    if len(tree) != len(rows) or list(tree) != sorted(tree):
        return None
    for root, path in tree:
        if root not in ROOTS or b"\0" in path:
            return None
        if any(p in (b"", b".", b"..") or len(p) > 255 for p in path.split(b"/")):
            return None
        parents = ancestors(path)
        if filtered and (not included(path) or any(map(excluded, parents + [path]))):
            return None
        for parent in parents:
            if (not filtered or included(parent)) and tree.get((root, parent)) != "dir":
                return None
    return tree


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def key(root, path):
    try:
        return dict(root=root, path=path.decode())
    except UnicodeDecodeError:
        return dict(root=root, path=None, path_hex=path.hex())


def metadata(kind):
    if kind == "file":
        return dict(kind=kind, mode="0644", size=0, sha256=hashlib.sha256(b"").hexdigest())
    if kind == "symlink":
        return dict(kind=kind, mode="0777", target="dangling")
    return dict(kind=kind, mode="0755" if kind == "dir" else "0600")


def snapshot(rows, filtered):
    # Seal the supplied order verbatim, even for duplicate and invalid keys.
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS,
                  include=INCLUDE if filtered else [], exclude=EXCLUDE if filtered else [],
                  entries=len(rows))
    body = b"".join(line(dict(**key(r, p), **metadata(k))) for r, p, k in rows)
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body


def changes(tree, reverse):
    for (root, path), kind in sorted(tree.items()):
        value = metadata(kind)
        yield line(dict(schema="pathquill.change.v1", **key(root, path),
                        event="removed" if reverse else "added",
                        before=value if reverse else None, after=None if reverse else value))


def generated(seed, filtered):
    rng = random.Random(seed)
    names = [b"a", b"a!", b"a.", b"a0", b"b", b"b\x01", b"\xf0", b"\xff",
             b"skip", b"omitted", b"selected", b"drop.tmp", b"keep.keep", b"1\n2"]
    tree = {}
    for root in ("A", "z"):
        for _ in range(45):
            parts = [rng.choice(names) for _ in range(rng.randrange(1, 6))]
            path = b"/".join(parts)
            tree.setdefault((root, path), rng.choice(NON_DIRS))
            for parent in ancestors(path):
                tree[root, parent] = "dir"
        # An always-selected directory with a child, for controlled mutations.
        tree[root, b"all"] = "dir"
        tree[root, b"all/leaf"] = "file"
    return [(root, path, kind) for (root, path), kind in sorted(tree.items())
            if not filtered or (included(path) and not any(map(excluded, ancestors(path) + [path])))]


class Hierarchy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-hierarchy-")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def run_cli(self, args, status, expected=b""):
        proc = subprocess.run([CLI, *args], cwd=self.work, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, status, (args, proc.stderr[:500]))
        if status == 2:
            self.assertTrue(proc.stderr, args)
        self.assertEqual(proc.stdout, expected, args)

    def compare(self, rows, *, valid, filtered=False, extra=False):
        tree = full_map(rows, filtered)
        self.assertEqual(tree is not None, valid, "fixture and full-map oracle disagree")
        (self.work / "blank").write_bytes(snapshot([], filtered))
        (self.work / "candidate").write_bytes(snapshot(rows, filtered))
        if tree is None:
            self.run_cli(["verify", "candidate"], 2)
            self.run_cli(["diff", "blank", "candidate"], 2)
            self.run_cli(["diff", "--check", "candidate", "blank"], 2)
            if extra:
                self.run_cli(["diff", "--summary", "candidate", "blank"], 2)
                self.run_cli(["diff", "--moves", "blank", "candidate"], 2)
            return
        report = line(dict(schema="pathquill.verify.v1", valid=True, entries=len(tree)))
        self.run_cli(["verify", "candidate"], 0, report)
        self.run_cli(["diff", "blank", "candidate"], 0, b"".join(changes(tree, False)))
        self.run_cli(["diff", "--check", "candidate", "blank"], int(bool(tree)),
                     b"".join(changes(tree, True)))

    def test_byte_windows_and_pending_siblings(self):
        self.compare([], valid=True)
        tree = {}
        for root, stem in [("A", b"a"), ("A0", b"\xff"), ("z", "雪".encode())]:
            tree[root, stem] = "dir"
            tree[root, stem + b"/\x80"] = "file"
            for byte in range(1, 256):
                if byte == ord("/"):
                    continue
                # Every byte below slash sorts between stem and stem/child.
                # The sibling with trailing '0' is exactly the upper bound.
                sibling = stem + bytes([byte])
                tree[root, sibling] = "dir"
                tree[root, sibling + b"/kid"] = NON_DIRS[byte % len(NON_DIRS)]
        for n in range(255):
            # 255 overlapping windows, all siblings at the same path depth.
            stem = b"X" + b"!" * n
            tree["A", stem] = "dir"
            tree["A", stem + b"/leaf"] = "file"
        for name in ("é", "e\u0301", "\u2028", "\u2029"):
            tree["z", name.encode()] = "file"
        rows = [(r, p, k) for (r, p), k in sorted(tree.items())]
        self.compare(rows, valid=True)

    def test_missing_misleading_or_nondirectory_ancestors(self):
        for kind in NON_DIRS:
            with self.subTest(kind=kind):
                self.compare([("A", b"x", kind), ("A", b"x!", "dir"),
                              ("A", b"x!/ok", "file"), ("A", b"x/child", "file")],
                             valid=False)
        for rows in (
            [("A", b"x!", "dir"), ("A", b"x/child", "file")],
            [("A", b"x", "dir"), ("A", b"x0/child", "file")],
            [("A", b"x", "dir"), ("A0", b"x/child", "file")],
            [("A", b"\xff", "dir"), ("z", b"\xff/deep", "dir")],
            [("A", b"x", "dir"), ("A", b"x/y/child", "file")],
            [("A", b"x/y", "dir"), ("A", b"x/y/child", "file")],
        ):
            with self.subTest(rows=rows):
                self.compare(rows, valid=False)

    def test_selected_grandparent_and_pruned_ancestors(self):
        valid = [(b"all", "dir"), (b"all/x", "file"), (b"q/\xfe", "file"),
                 (b"selected", "dir"), (b"selected/omitted/leaf.keep", "file"),
                 (b"unlisted/selected", "dir"), (b"unlisted/selected/sub/a.keep", "fifo"),
                 (b"unlisted/sub/\x80.keep", "file")]
        self.compare([("A", p, k) for p, k in sorted(valid)], valid=True, filtered=True)
        for path in (b"selected/omitted/a.keep", b"unlisted/selected/sub/a.keep",
                     b"all/x", b"q/\xc3\xa9", b"unlisted", b"skip/sub/x.keep",
                     b"h/a.tmp/x.keep", b"blocked/\xfe/y/leaf.keep"):
            with self.subTest(path=path):
                self.compare([("A", path, "file")], valid=False, filtered=True)
        self.compare([("A", b"selected", "symlink"),
                      ("A", b"selected/unlisted/leaf.keep", "file")], valid=False, filtered=True)
        self.compare([("A", b"all", "dir"), ("A", b"all/skip", "dir")],
                     valid=False, filtered=True)

    def test_generated_full_map_and_mutations(self):
        for seed in range(6):
            for filtered in (False, True):
                rows = generated(seed, filtered)
                with self.subTest(seed=seed, filtered=filtered):
                    self.compare(rows, valid=True, filtered=filtered)
                    index = rows.index(("z", b"all", "dir"))
                    if seed % 2:
                        del rows[index]
                    else:
                        rows[index] = ("z", b"all", "file")
                    self.compare(rows, valid=False, filtered=filtered)

    def test_order_membership_and_late_errors_emit_nothing(self):
        for rows in (
            [("z", b"p", "dir"), ("A", b"p", "dir")],
            [("A", b"\x80", "dir"), ("A", b"\x7f", "dir")],
            [("A", b"\xff", "dir"), ("A", b"\xc3\xa9", "dir")],
            [("A", b"x", "dir"), ("A", b"x", "file")],
            [("A", b"x", "dir"), ("A", b"x/../child", "file")],
            [("A", b"x", "dir"), ("A", b"x//child", "file")],
            [("A", b"x" * 256, "file")],
        ):
            with self.subTest(rows=rows):
                self.compare(rows, valid=False)
        # Enough early changes to overflow ordinary output buffers. Each
        # malformed tail still has a correct count and a valid checksum.
        prefix = [("z", f"f{i:04d}".encode(), "file") for i in range(1200)]
        for tail in (prefix[-1], ("z", b"a", "file"), ("z", b"\xff/child", "file"),
                     ("zz", b"unknown", "file")):
            with self.subTest(tail=tail):
                self.compare(prefix + [tail], valid=False, extra=True)


if __name__ == "__main__":
    unittest.main()

"""Offline delta/replay oracle. Run python3 tests/delta.py ./pathquill."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("zulu", "idle", "alpha")
INCLUDE = ["**/*.txt", "body/**"]
EXCLUDE = ["**/*.tmp", "**/cache"]
DIR = ("dir", 0o750, None)
FIFO = ("fifo", 0o600, None)
PAIRS = ("ab", "bc", "cd", "dc", "cb", "ba", "aa", "bb", "dd")


def file(data, mode=0o640):
    return "file", mode, data


def link(target):
    return "symlink", 0o777, target


def inventories():
    # Values describe selected entries, regardless of what the scanner reports.
    a = {
        ("alpha", b"body"): DIR,
        ("alpha", b"body/control-\n\t\"\\"): file(b"abc"),
        ("alpha", b"body/unchanged"): file(b"x" * 65537),
        ("alpha", b"body/mode"): file(b"no bytes changed"),
        ("alpha", b"body/old"): file(b"relocated"),
        ("alpha", b"body/nonutf-\xff"): link(b"missing"),
        ("alpha", b"body/branch"): DIR,
        ("alpha", b"body/branch/pipe"): FIFO,
        ("alpha", b"body/retype"): file(b""),
        ("alpha", "other/雪.txt".encode()): file(b"parent omitted by glob"),
        ("alpha", b"wire.txt"): link(b"missing"),
        ("zulu", b"wire.txt"): file(b"same path, other root"),
    }
    b = dict(a)
    del b["alpha", b"body/old"], b["alpha", b"body/branch/pipe"]
    b.update({
        ("alpha", b"body/control-\n\t\"\\"): file(b"xyz"),
        ("alpha", b"body/mode"): file(b"no bytes changed", 0o751),
        ("alpha", b"body/new"): file(b"relocated"),
        ("alpha", b"body/nonutf-\xff"): link(b"target-\xfe"),
        ("alpha", b"body/branch"): file(b"no children left"),
        ("alpha", b"body/retype"): DIR,
        ("alpha", b"body/retype/\x80"): file(b"child"),
        ("alpha", b"wire.txt"): link("雪\nmissing".encode()),
        ("zulu", b"wire.txt"): FIFO,
    })
    c = dict(b)
    del c["alpha", b"body/nonutf-\xff"], c["alpha", b"body/retype/\x80"]
    c["alpha", b"body/retype"] = link(b"missing")
    c["alpha", "other/雪.txt".encode()] = file(b"updated")
    c["zulu", b"wire.txt"] = file(b"\0\0")
    c["zulu", b"added-\xf0.txt"] = link(b"\xff")
    return {"a": a, "b": b, "c": c, "d": {}}


def raw(field, data):
    try:
        return {field: data.decode("utf-8")}
    except UnicodeDecodeError:
        return {field: None, field + "_hex": data.hex()}


def fields(entry):
    kind, mode, data = entry
    row = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        row.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    elif kind == "symlink":
        row.update(raw("target", data))
    return row


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def seal(header, rows):
    body = b"".join(map(line, rows))
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, digest


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=sorted(ROOTS), include=INCLUDE,
                  exclude=EXCLUDE, entries=len(tree))
    rows = [dict(root=label, **raw("path", path), **fields(value))
            for (label, path), value in sorted(tree.items())]
    return seal(header, rows)


def delta(old, new):
    rows = []
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) == new.get(key):
            continue
        label, path = key
        row = dict(root=label, **raw("path", path), op="put" if key in new else "drop")
        if key in new:
            row.update(fields(new[key]))
        rows.append(row)
    header = dict(schema="pathquill.delta.v1", base=snapshot(old)[1],
                  target=snapshot(new)[1], changes=len(rows))
    return seal(header, rows)[0]


def populate(work, name, tree):
    # Place each version in distinct roots. The names never enter the documents.
    for label in ROOTS:
        root = work / name / label
        (root / "cache").mkdir(parents=True)
        (root / "cache/hidden.txt").write_bytes(name.encode())
        (root / "ignored.bin").write_bytes(b"not included")
    for (label, raw_path), (kind, mode, data) in sorted(tree.items()):
        path = work / name / label / os.fsdecode(raw_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "dir":
            path.mkdir()
        elif kind == "file":
            path.write_bytes(data)
        elif kind == "symlink":
            os.symlink(data, os.fsencode(path))
        else:
            os.mkfifo(path)
        if kind != "symlink":
            path.chmod(mode)
    if tree:
        (work / name / "alpha/body/ignored.tmp").write_bytes(name.encode())


def invoke(cwd, *args, status=0):
    p = subprocess.run([CLI, *args], cwd=cwd, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=12)
    if p.returncode != status:
        raise AssertionError(f"{args}: got {p.returncode}, expected {status}: {p.stderr!r}")
    if status and (p.stdout or not p.stderr):
        raise AssertionError(f"{args}: expected diagnostic without partial output: {p!r}")
    return p.stdout


class OfflineDelta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-delta-")
        cls.addClassCleanup(temp.cleanup)
        cls.archive = Path(temp.name) / "relocated α"
        cls.trees = inventories()
        cls.manifests = {name: snapshot(tree)[0] for name, tree in cls.trees.items()}
        cls.patches = {a + b: delta(cls.trees[a], cls.trees[b]) for a, b in PAIRS}
        with tempfile.TemporaryDirectory(prefix="pathquill-capture-") as capture:
            work = Path(capture)
            staging = Path(temp.name) / "staging"
            staging.mkdir()
            policy = [arg for flag, items in (("--include", INCLUDE), ("--exclude", EXCLUDE))
                      for item in items for arg in (flag, item)]
            for name, tree in cls.trees.items():
                populate(work, name, tree)
                roots = [arg for label in ROOTS for arg in ("--root", f"{label}={name}/{label}")]
                data = invoke(work, "snapshot", *roots, *policy)
                (staging / name).write_bytes(data)
                if name == "a":
                    # Different policy, identical selected records.
                    (staging / "filters").write_bytes(
                        invoke(work, "snapshot", *roots, *policy, "--exclude", "unused"))
                    (staging / "labels").write_bytes(
                        invoke(work, "snapshot", *roots[:2], *roots[4:], *policy))
                (work / name).rename(work / f"gone-{name}")
            staging.rename(cls.archive)
        # All trees have now been deleted by TemporaryDirectory cleanup.
        # Use independent patch bytes so a shared encoder/decoder bug cannot pass.
        for pair, patch in cls.patches.items():
            (cls.archive / pair).write_bytes(patch)

    def test_snapshot_oracle_matches_captures(self):
        for name, expected in self.manifests.items():
            with self.subTest(name=name):
                self.assertEqual((self.archive / name).read_bytes(), expected)
        for variant in ("filters", "labels"):
            altered = (self.archive / variant).read_bytes()
            self.assertNotEqual(altered, self.manifests["a"])
            self.assertEqual(altered.partition(b"\n")[2], self.manifests["a"].partition(b"\n")[2])

    def test_exact_delta_bytes_in_both_directions_and_identity(self):
        for pair in PAIRS:
            with self.subTest(pair=pair):
                self.assertEqual(invoke(self.archive, "delta", *pair), self.patches[pair])

    def test_replay_independently_encoded_patches(self):
        for pair in PAIRS:
            with self.subTest(pair=pair):
                self.assertEqual(invoke(self.archive, "replay", pair[0], pair), self.manifests[pair[1]])

    def test_chain_replay_across_type_changes_and_empty_states(self):
        for route in ("abbc", "abcd", "ddcba", "abcddcbaa"):
            with self.subTest(route=route):
                chain = [a + b for a, b in zip(route, route[1:])]
                self.assertEqual(invoke(self.archive, "replay", route[0], *chain),
                                 self.manifests[route[-1]])

    def test_output_round_trip(self):
        self.assertEqual(invoke(self.archive, "delta", "a", "b", "--output", "new Δ"), b"")
        self.assertEqual((self.archive / "new Δ").read_bytes(), self.patches["ab"])
        self.assertEqual(invoke(self.archive, "replay", "a", "new Δ", "bc",
                                "--output", "rebuilt"), b"")
        self.assertEqual((self.archive / "rebuilt").read_bytes(), self.manifests["c"])
        invoke(self.archive, "verify", "rebuilt")

    def test_equal_rows_with_incompatible_policy_are_rejected(self):
        for variant in ("filters", "labels"):
            with self.subTest(variant=variant):
                invoke(self.archive, "delta", "a", variant, status=2)



class CorruptDelta(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-reject-delta-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trees = inventories()
        for ident, tree in self.trees.items():
            (self.root / ident).write_bytes(snapshot(tree)[0])
        self.ab = delta(self.trees["a"], self.trees["b"])
        (self.root / "ab").write_bytes(self.ab)

    def reject(self, content, base="a", first=()):
        (self.root / "test").write_bytes(content)
        result = self.root / "rebuilt"
        args = ("replay", base, *first, "test")
        invoke(self.root, *args, status=2)
        invoke(self.root, *args, "--output", result, status=2)
        self.assertFalse(result.exists())
        self.assertFalse(list(self.root.glob(".pathquill-*.tmp")))

    def test_damaged_chain_has_no_partial_output(self):
        bc = delta(self.trees["b"], self.trees["c"])
        header, *rows = [json.loads(line) for line in bc.split(b"\n")[:-1]]
        for invalid in (b"", bc[:-1], bc + b"\n", bc.replace(b'"put"', b'"bad"', 1),
                        bc[:25] + b"\x00" + bc[26:], bc + line(rows[-1]),
                        b"".join(bc.splitlines(keepends=True)[:-1]),
                        bc.replace(header["sha256"].encode(), b"0" * 64),
                        bc.replace(b'"changes":', b'"changes":0'),
                        self.ab):
            with self.subTest(size=len(invalid)):
                self.reject(invalid, first=("ab",))

    def test_even_resealed_invalid_operations_are_rejected(self):
        header, *rows = [json.loads(line) for line in self.ab.split(b"\n")[:-1]]
        header.pop("sha256")
        def rebuild(ops, **override):
            prefix = dict(header, changes=len(ops))
            prefix.update(override)
            return seal(prefix, ops)[0]
        unchanged = dict(root="alpha", path="body", op="put", **fields(DIR))
        missing = dict(root="alpha", path="body/absent", op="drop")
        # Correct final digest and valid seal, but the operation sequence
        # contains a duplicate, an unnecessary put or a nonexistent drop.
        invalid = [rebuild(rows + [rows[-1]]), rebuild(rows[::-1]), rebuild([unchanged] + rows),
                   rebuild([missing] + rows), rebuild(rows, target="0" * 64),
                   rebuild(rows, base="f" * 64), rebuild([dict(rows[0], op="overwrite")] + rows[1:])]
        for data in invalid:
            with self.subTest(size=len(data)):
                self.reject(data)
        # These targets have valid hashes and deliberately invalid layout.
        before = self.trees["a"]
        for key, value in [
            (("alpha", b"body"), file(b"cannot own children")),
            (("alpha", b"body/leak.tmp"), file(b"excluded")),
            (("alpha", b"body/../escape"), DIR),
            (("alpha", b"body//two"), DIR),
            (("alpha", b"not-included"), DIR),
            (("unknown", b"body/other"), DIR),
        ]:
            with self.subTest(key=key):
                after = dict(before)
                after[key] = value
                self.reject(delta(before, after))

    def test_no_clobber_or_symlink_following(self):
        keep = self.root / "keep"
        keep.write_bytes(b"keep")
        (self.root / "symbol").symlink_to("keep")
        (self.root / "patch-link").symlink_to("ab")
        (self.root / "ancestor").symlink_to(".")
        os.mkfifo(self.root / "pipe")
        for cmd in [("delta", "a", "b"), ("replay", "a", "ab")]:
            for candidate in ["keep", "symbol", "ancestor/new", "pipe"]:
                invoke(self.root, *cmd, "--output", candidate, status=2)
        for args in (("replay", "a", "pipe"), ("replay", "a", "patch-link"),
                     ("delta", "a"), ("replay", "a"), ("replay", "a", "b"),
                     ("replay", "c", "ab"), ("delta", "a", "b", "--moves")):
            invoke(self.root, *args, status=2)
        self.assertEqual(keep.read_bytes(), b"keep")
        self.assertFalse((self.root / "new").exists())


if __name__ == "__main__":
    unittest.main()

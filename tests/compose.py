"""Offline snapshot composition. Run python3 -B tests/compose.py ./pathquill -v."""

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import events as m  # Canonical fixture encoder and CLI argument.


INCLUDE = ("**/*.leaf", "tree/**")
EXCLUDE = ("**/private",)
DIR = ("dir", 0o750, None)
RAW = b"sparse/\xff.leaf"
ALPHA = {
    b"tree": DIR, b"tree/branch": DIR, b"tree/branch.extra": m.file(b"before child"),
    b"tree/branch/\x80": m.file(b"low"), b"tree/branch/\xff": m.file(b"high"),
    b"tree/branch/z": m.file(b"ascii"), b'tree/quote"\\\n\t': m.file(b"\0", 0o751),
    RAW: ("symlink", 0o777, b"missing-\xfe"),
}
ZULU = {RAW: m.file(b"same relative path"), "line\n雪.leaf".encode(): m.file(b"unicode")}
MIDDLE = {b"only.leaf": m.file(b"third")}
LEFT = {"alpha": ALPHA, "empty": {}, "shared": {b"left.leaf": m.file(b"hidden left")}}
RIGHT = {"zulu": ZULU, "vacant": {}, "shared": {b"right.leaf": m.file(b"hidden right")}}
THIRD = {"M": MIDDLE, "void": {}}
SWAPPED = {"alpha": ZULU, "empty": {}, "zulu": ALPHA}
SWAP = ("--rename", "zulu=alpha", "--label=zulu", "--label", "empty",
        "--rename=alpha=zulu", "--label", "alpha", "--label", "alpha")


def snapshot(roots, include=INCLUDE, exclude=EXCLUDE):
    rows = [dict(root=root, **m.raw("path", path), **m.fields(roots[root][path]))
            for root in sorted(roots) for path in sorted(roots[root])]
    header = dict(schema="pathquill.snapshot.v1", roots=sorted(roots), include=include,
                  exclude=exclude, entries=len(rows))
    return m.seal(header, rows)


def install(home, roots):
    """Rebind only the expected output labels after the offline operations."""
    flags = []
    for i, label in enumerate(sorted(roots, reverse=True)):
        top = home / f"local-{i}"
        flags.extend(["--root", f"{label}={top}"])
        (top / "private").mkdir(parents=True)
        (top / "private/hidden.leaf").write_bytes(b"outside saved policy")
        (top / "other").write_bytes(b"not included")
        for name, (kind, mode, payload) in sorted(roots[label].items()):
            path = top / os.fsdecode(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            if kind == "symlink":
                os.symlink(payload, os.fsencode(path))
                continue
            if kind == "dir":
                path.mkdir()
            else:
                path.write_bytes(payload)
            path.chmod(mode)
    return flags


class Compose(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-compose-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "saved"
        self.out.mkdir()
        for name, roots in (("left", LEFT), ("right", RIGHT), ("third", THIRD),
                            ("--donor", THIRD), ("empty-only", {"empty": {}})):
            (self.home / name).write_bytes(snapshot(roots)[0])

    def run_cli(self, *args, expected=b"", code=0):
        p = subprocess.run([m.CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12, umask=0)
        self.assertEqual(p.returncode, code, (args, p.stderr[:400]))
        self.assertEqual(p.stdout, expected, args)
        if code == 2:
            self.assertTrue(p.stderr, args)

    def compose(self, roots, *args):
        expected = snapshot(roots)[0]
        self.run_cli("compose", *args, expected=expected)
        prior = set(self.out.iterdir())
        name = self.out / f"result Δ-{len(prior)}"
        self.run_cli("compose", "--output", name, *args)
        self.assertEqual(set(self.out.iterdir()), prior | {name})
        self.assertEqual(name.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(name.read_bytes(), expected)
        return name

    def test_identity_default_union_and_empty_labels(self):
        self.compose(LEFT, "left")
        self.compose(LEFT, "--rename", "alpha=alpha", "left")
        self.compose({"empty": {}}, "empty-only")
        self.compose({**LEFT, **THIRD}, "third", "left")
        self.compose({**LEFT, **THIRD}, "left", "--", "--donor")
        self.compose({"empty": {}, "vacant": {}}, "--label", "vacant", "left",
                     "--label=empty", "right")
        long_label = "A-._" + "9" * 60
        self.compose({long_label: {}}, "left", "--label=empty", f"--rename=empty={long_label}")

    def test_original_label_selection_and_simultaneous_renames(self):
        self.compose(SWAPPED, "right", *SWAP, "left")
        self.compose(SWAPPED, "left", "right", *SWAP)
        # Both hidden copies of shared are outside the selection. A rename
        # can therefore reuse their name without importing either one's data.
        self.compose({"shared": ALPHA}, "right", "third", "--label", "alpha",
                     "--rename", "alpha=shared", "left")
        self.compose({"zulu": ALPHA, "M": ZULU, "alpha": MIDDLE}, "third", "right", "left",
                     "--label", "alpha", "--label=M", "--label", "zulu",
                     "--rename=M=alpha", "--rename=alpha=zulu", "--rename=zulu=M")
        self.compose({"alpha": {}, "empty": ALPHA}, "left", "--label", "alpha",
                     "--label", "empty", "--rename", "alpha=empty", "--rename=empty=alpha")

    def test_delta_and_live_rebinding_use_renamed_labels(self):
        before = self.compose(SWAPPED, "left", "right", *SWAP)
        edited = {**ZULU, RAW: m.file(b"replacement bytes", 0o700)}
        (self.home / "edited").write_bytes(snapshot({**RIGHT, "zulu": edited})[0])
        latest = {**SWAPPED, "alpha": edited}
        after = self.compose(latest, *SWAP, "edited", "left")
        header = dict(schema="pathquill.delta.v1", base=snapshot(SWAPPED)[1],
                      target=snapshot(latest)[1], changes=1)
        put = dict(root="alpha", **m.raw("path", RAW), op="put", **m.fields(edited[RAW]))
        step = self.out / "step"
        self.run_cli("delta", before, after, "--output", step)
        self.assertEqual(step.read_bytes(), m.seal(header, [put])[0])
        self.run_cli("replay", before, step, expected=snapshot(latest)[0])
        flags = install(self.home, latest)
        self.run_cli("check", after, *flags)
        self.run_cli("check", before, "--step", step, *flags)

    def footprint(self):
        state = {}
        for parent in (self.home, self.out):
            for name in parent.iterdir():
                meta = name.lstat()
                body = name.read_bytes() if stat.S_ISREG(meta.st_mode) else None
                if stat.S_ISLNK(meta.st_mode):
                    body = os.readlink(name)
                state[name] = meta.st_ino, meta.st_mode, meta.st_nlink, body
        return state

    def fail_compose(self, *args):
        before = self.footprint()
        self.run_cli("compose", *args, code=2)
        self.assertEqual(self.footprint(), before, "input modified or staging residue")

    def test_even_unused_donors_require_matching_policy_and_complete_validation(self):
        damaged = snapshot(RIGHT)[0].replace(b"0640", b"0641", 1)
        self.assertNotEqual(damaged, snapshot(RIGHT)[0])
        # A sealed orphan still violates tree/**, which selects its parent.
        invalid = {
            "orphan": snapshot({"bad": {b"tree/lost": m.file(b"orphan")}})[0],
            "wrong-hash": damaged, "truncated": snapshot(RIGHT)[0][:-1],
            "include": snapshot(THIRD, include=("**/*.leaf", "tree/**/**"))[0],
            "exclude": snapshot(THIRD, exclude=("**/private", "skip"))[0],
        }
        for name, data in invalid.items():
            (self.home / name).write_bytes(data)
            with self.subTest(name=name):
                args = ("left", "--label", "alpha", name)
                self.fail_compose(*args)
                self.fail_compose(*args, "--output", "saved/partial")

    def test_source_ambiguity_and_invalid_rename_rules(self):
        cases = [(), ("left", "right"), ("left", "left", "--label", "alpha"),
                 ("left", "empty-only", "--label", "empty"),
                 ("left", "--label", "missing"), ("left", "--rename", "missing=valid"),
                 ("left", "--label", "alpha", "--rename", "empty=ignored"),
                 ("left", "--label", "alias", "--rename", "alpha=alias"),
                 ("left", "--rename", "alpha=empty"),
                 ("left", "--rename", "alpha=x", "--rename", "empty=x"),
                 ("left", "--rename", "alpha=x", "--rename=alpha=x"),
                 ("left", "--rename", "alpha=x", "--rename=alpha=y")]
        cases += [("left", f"--rename={bad}") for bad in (
            "", "alpha", "=alias", "alpha=", "alpha=x=y", "alpha=.", "alpha=..",
            "alpha=a/b", "alpha=é", "alpha=" + "n" * 65)]
        for args in cases:
            with self.subTest(args=args):
                self.fail_compose(*args, "--output", "saved/no")

    def test_command_scope_and_no_clobber(self):
        for flags in (("--only", "tree/**"), ("--omit", "tree"), ("--root", "alpha=saved"),
                      ("--summary",), ("--check",), ("--filters-from", "left"),
                      ("--include", "*"), ("--output", "saved/one", "--output=saved/two")):
            with self.subTest(flags=flags):
                self.fail_compose("left", *flags)
        (self.out / "keep").write_bytes(b"unchanged")
        os.link(self.home / "left", self.out / "hard")
        (self.out / "dangling").symlink_to("missing")
        (self.home / "parent").symlink_to("saved")
        (self.home / "source").symlink_to("left")
        self.fail_compose("source", "--output", "saved/no")
        for name in ("left", "saved/keep", "saved/hard", "saved/dangling", "parent/new"):
            with self.subTest(name=name):
                self.fail_compose("left", f"--output={name}")


if __name__ == "__main__":
    unittest.main()

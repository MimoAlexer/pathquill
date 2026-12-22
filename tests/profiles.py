"""Black-box filter import/export checks. Run python3 tests/profiles.py ./pathquill."""

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
LIMIT = 16 * 1024 * 1024
ROOTS = ("--root", "zulu=second", "--root", "alpha=live")
INCLUDE = sorted(["**/*.txt", "src/?.bin", "雪/🚀?.md", 'quote"and\\slash\nend', " both spaces "])
EXCLUDE = sorted(["**/.cache", "**/skip*.txt"])
SOURCES = ("edited.json", "export.json", "origin")
# Deliberately noncanonical order, escaped key, escaped slash, duplicate
# patterns, a UTF-16 surrogate pair, and literal whitespace inside patterns.
EDITED = br'''{
    "exclude" : ["**\/skip*.txt", "**/.cache", "**/.cache"],
    "incl\u0075de": [
        "src/?.bin", "quote\"and\\slash\nend",
        "\u96ea\/\uD83D\uDE80?.md", " both spaces ",
        "**\u002f*.txt", "**/*.txt"
    ],
    "schema" : "pathquill.filters.v1"
}'''


def encode(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


CANONICAL = encode(dict(schema="pathquill.filters.v1", include=INCLUDE, exclude=EXCLUDE))
EMPTY = encode(dict(schema="pathquill.filters.v1", include=[], exclude=[]))


def flags(include, exclude):
    return tuple(word for flag, patterns in ((include, INCLUDE), (exclude, EXCLUDE))
                 for pattern in patterns for word in (flag, pattern))


CAPTURE = flags("--include", "--exclude")
SELECT = flags("--only", "--omit")


def put(root, path, data=b"fixture"):
    target = root / os.fsdecode(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


class Profiles(unittest.TestCase):
    @classmethod
    def invoke(cls, *args, status=0, **kwargs):
        result = subprocess.run([CLI, *args], cwd=cls.base, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=15, **kwargs)
        if result.returncode != status:
            raise AssertionError(f"{args}: exit {result.returncode}, wanted {status}, "
                                 f"stderr {result.stderr[:400]!r} stdout {result.stdout[:200]!r}")
        if status == 2:
            if result.stdout or not result.stderr:
                raise AssertionError(f"{args}: expected a diagnostic only, got {result!r}")
            if b"pathquill: ready" in result.stderr.splitlines() or b"pathquill.scan.v1" in result.stderr:
                raise AssertionError(f"{args}: started scanning before rejecting input")
        return result

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-profiles-")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        (cls.base / "edited.json").write_bytes(EDITED)  # No final LF.
        (cls.base / "empty.json").write_bytes(EMPTY)
        donor = cls.base / "donor"
        put(donor, "never-export-this-file.txt")
        cls.origin = cls.invoke("snapshot", "--root", "originalLabel=donor", *CAPTURE).stdout
        (cls.base / "origin").write_bytes(cls.origin)
        donor.rename(cls.base / "former-donor")
        changed = cls.origin.replace(b"never-export-this-file.txt", b"never-export-that-file.txt")
        if changed == cls.origin:
            raise AssertionError("donor fixture lacks a selected row")
        (cls.base / "corrupt").write_bytes(changed)
        (cls.base / "truncated").write_bytes(cls.origin.partition(b"\n")[0] + b"\n")

        a, z = cls.base / "live", cls.base / "second"
        for path in ("src/q.bin", b"src/\xff.bin", "src/é.bin", "src/ab.bin", "雪/🚀X.md",
                     "雪/🚀é.md", 'quote"and\\slash\nend', " both spaces ", "both spaces",
                     ".dot.txt", "deep/.cache/hidden.txt", "deep/skip-tree.txt/leaf.txt",
                     "deep/topic.txt", "deep/skip-one.txt", "unselected.log"):
            put(a, path)
        put(a, "before.txt", b"unique to this rename")
        put(z, "second.txt")
        (cls.base / "before").write_bytes(cls.invoke("snapshot", *ROOTS).stdout)
        (a / "before.txt").rename(a / "after.txt")
        for path in (b"src/\xff.bin", "src/é.bin", "deep/.cache/hidden.txt", "unselected.log"):
            put(a, path, b"changed")
        put(z, "second.txt", b"another label")
        cls.after = cls.invoke("snapshot", *ROOTS).stdout
        (cls.base / "after").write_bytes(cls.after)
        cls.selected = cls.invoke("snapshot", *ROOTS, *CAPTURE).stdout
        if cls.invoke("inspect", "--filters", "origin", "--output", "export.json").stdout:
            raise AssertionError("export to a file must leave stdout empty")

    def test_export_only_patterns_and_canonical_order(self):
        self.assertEqual(self.invoke("inspect", "--filters", "origin").stdout, CANONICAL)
        self.assertEqual(self.invoke("inspect", "--filters", "before").stdout, EMPTY)
        self.assertEqual((self.base / "export.json").read_bytes(), CANONICAL)
        self.assertEqual((self.base / "export.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.invoke("snapshot", *ROOTS, "--filters-from", "empty.json").stdout,
                         self.after)

    def test_capture_rebind_and_watch_restore_only_patterns(self):
        header, *entries = [json.loads(row) for row in self.selected.split(b"\n")[:-1]]
        self.assertEqual(header["roots"], ["alpha", "zulu"])
        self.assertEqual((header["include"], header["exclude"]), (INCLUDE, EXCLUDE))
        paths = [(e["root"], e["path"].encode() if e["path"] is not None
                  else bytes.fromhex(e["path_hex"])) for e in entries]
        wanted = [("alpha", p) for p in (b".dot.txt", b"after.txt", b"deep/topic.txt",
                  b"src/q.bin", b"src/\xff.bin", "雪/🚀X.md".encode(), b" both spaces ",
                  b'quote"and\\slash\nend')]
        self.assertEqual(paths, sorted(wanted + [("zulu", b"second.txt")]))
        for i, source in enumerate(SOURCES):
            with self.subTest(source=source):
                args = ("--filters-from", source, *ROOTS)
                self.assertEqual(self.invoke("snapshot", *args).stdout, self.selected)
                checkpoint = f"watch-{i}"
                p = self.invoke("watch", *args, "--scans", "1", "--checkpoint", checkpoint)
                self.assertEqual(p.stdout, b"")
                self.assertIn(b"pathquill: ready", p.stderr.splitlines())
                self.assertEqual((self.base / checkpoint).read_bytes(), self.selected)

    def test_compatible_capture_policy_requires_matching_rule_strings(self):
        a = self.invoke("snapshot", *ROOTS, "--include", "src/**").stdout
        b = self.invoke("snapshot", *ROOTS, "--include", "src/**/**").stdout
        self.assertEqual(a.partition(b"\n")[2], b.partition(b"\n")[2])
        self.assertNotEqual(a, b)
        (self.base / "rule-a").write_bytes(a)
        (self.base / "rule-b").write_bytes(b)
        self.invoke("diff", "rule-a", "rule-b", status=2)
        c = self.invoke("snapshot", *ROOTS, "--filters-from", "rule-a").stdout
        self.assertEqual(a, c)
        d = self.invoke("snapshot", *ROOTS, "--include", "src/**", "--include", "src/**").stdout
        self.assertEqual(a, d)

    def test_selection_is_equivalent_to_only_and_omit(self):
        for args, status in (
            (("inspect", "after", "--kind", "file", "--largest", "7"), 0),
            (("inspect", "before", "--summary"), 0),
            (("diff", "--moves", "--check", "before", "after"), 1),
            (("check", "before", *ROOTS, "--moves", "--summary"), 1),
            (("history", "--check", "before", "after", "before"), 1),
        ):
            common = (*args, "--label", "alpha")
            expected = self.invoke(*common, *SELECT, status=status).stdout
            self.assertTrue(expected)
            for source in SOURCES:
                with self.subTest(args=args, source=source):
                    p = self.invoke(*common, "--filters-from", source, status=status)
                    self.assertEqual(p.stdout, expected)
        # Report filtering must not narrow a live check's saved inventory.
        self.invoke("check", "before", *ROOTS, "--label", "alpha", "--filters-from", "origin",
                    "--checkpoint", "complete", status=1)
        self.assertEqual((self.base / "complete").read_bytes(), self.after)

    def test_whitespace_and_size_boundary(self):
        target = self.base / "padded"
        padded = b" \t\r\n" + EDITED + b"\t\r\n "
        target.write_bytes(padded.ljust(LIMIT, b" "))
        self.assertEqual(self.invoke("snapshot", *ROOTS, "--filters-from=padded").stdout,
                         self.selected)
        with target.open("ab") as out:
            out.write(b"\n")
        self.invoke("snapshot", *ROOTS, "--stats", "--filters-from", "padded", status=2)

    def test_large_snapshot_donor_uses_manifest_limits(self):
        # A snapshot larger than 16 MiB still provides a small policy. Generate
        # canonical records in bounded space without creating actual symlinks.
        target = "d/" * 2040 + "x"
        header = dict(schema="pathquill.snapshot.v1", roots=["largeDonor"], include=INCLUDE,
                      exclude=EXCLUDE, entries=4096)
        template = encode(dict(root="largeDonor", path="item-%04d.txt", kind="symlink",
                               mode="0777", target=target))
        digest = hashlib.sha256(encode(header))
        for i in range(header["entries"]):
            digest.update(template % i)
        header["sha256"] = digest.hexdigest()
        donor = self.base / "large.ndjson"
        with donor.open("wb") as out:
            out.write(encode(header))
            for i in range(header["entries"]):
                out.write(template % i)
        self.assertGreater(donor.stat().st_size, LIMIT)
        self.assertEqual(self.invoke("snapshot", *ROOTS, "--filters-from", "large.ndjson").stdout,
                         self.selected)

    def test_invalid_json_structure_unicode_and_globs(self):
        def pattern(value):
            return EMPTY.replace(b'"include":[]', b'"include":[' + value + b']')

        invalid = [
            b"", b"[]", b"{}", b"null", EDITED + b"{}", EDITED + b" trailing",
            EMPTY.replace(b'"exclude":[]', b'"unknown":[]'),
            EMPTY.replace(b'"include":[],', b""),
            EMPTY.replace(b"filters.v1", b"filters.v2"),
            EMPTY.replace(b'"exclude":[]', b'"exclude":null'),
            EMPTY.replace(b'{"schema"', b'{"roots":["alpha"],"schema"'),
            EMPTY.replace(b'{"schema"', br'{"incl\u0075de":[],"schema"'),
            EMPTY.replace(b'{"schema"', b'{"schema":"pathquill.filters.v1","schema"'),
            EMPTY.replace(b'"exclude":[]', b'"exclude":[],"exclude":[]'),
            EMPTY.replace(b'"exclude":[]', b'"exclude":["a//b"]'),
        ]
        invalid.extend(pattern(value) for value in (
            b"null", b"1", b"[]", b"true", b'""', b'"../bad"', b'"/absolute"', b'"a**b"',
            br'"x\u0000y"', b'"x\0y"', b'"\xff"', b'"\xc0\x80"', b'"\xed\xa0\x80"',
            br'"\ud800"', br'"\udc00"', br'"\ud800\u0041"', br'"\u12x4"', br'"\v"',
            b'"unterminated', b'"line\nbreak"', b'"ok",',
        ))
        for doc in invalid:
            with self.subTest(document=doc[:100]):
                (self.base / "bad.json").write_bytes(doc)
                self.invoke("snapshot", *ROOTS, "--filters-from", "bad.json", "--stats", status=2)

    def test_corrupt_or_truncated_donor_fails_before_work(self):
        for source in ("corrupt", "truncated"):
            with self.subTest(source=source):
                auth = ("--filters-from", source)
                self.invoke("snapshot", *ROOTS, *auth, "--stats", "--output", "unused", status=2)
                self.invoke("watch", *ROOTS, *auth, "--scans", "1", "--stats",
                            "--checkpoint", "unused", status=2)
                self.invoke("check", "before", *ROOTS, *auth, "--stats", status=2)
                self.invoke("diff", "before", "after", *auth, status=2)
                self.invoke("history", "before", "after", *auth, status=2)
                self.invoke("inspect", "after", *auth, status=2)
                self.invoke("inspect", "--filters", source, status=2)
                self.invoke("inspect", "--filters", source, "--output", "unused", status=2)
                self.assertFalse((self.base / "unused").exists())

    def test_conflicting_options_even_with_empty_filter_lists(self):
        profile = ("--filters-from", "empty.json")
        for cmd in (("snapshot", *ROOTS), ("watch", *ROOTS, "--scans", "1")):
            self.invoke(*cmd, "--include", "*.txt", *profile, status=2)
            self.invoke(*cmd, *profile, "--exclude", "*.txt", status=2)
        self.invoke("watch", *ROOTS, "--from", "before", *profile, "--scans", "1", status=2)
        self.invoke("snapshot", *ROOTS, *profile, *profile, status=2)
        for cmd in (("inspect", "after"), ("check", "before", *ROOTS),
                    ("diff", "before", "after"), ("history", "before", "after")):
            self.invoke(*cmd, *profile, "--omit", "src", status=2)
            self.invoke(*cmd, "--only", "*.txt", *profile, status=2)
        for extra in (("--kind", "file"), ("--min-bytes", "0"), ("--max-bytes", "0"),
                      ("--label", "alpha"), ("--largest", "2"), ("--summary",),
                      ("--sha256", "e" * 64), ("--check",),
                      ("--only", "**"), ("--omit", "src"), profile):
            self.invoke("inspect", "--filters", "after", *extra, status=2)
        self.invoke("inspect", "after", "--output", "unexpected", "--output", "second", status=2)
        self.assertFalse((self.base / "unexpected").exists())

    def test_no_symlink_inputs_and_no_nonregular_files(self):
        (self.base / "profile-link").symlink_to("edited.json")
        (self.base / "origin-link").symlink_to("origin")
        (self.base / "alias").symlink_to(".")
        os.mkfifo(self.base / "profile-fifo")
        for name in ("profile-link", "origin-link", "alias/edited.json", "alias/origin",
                     "profile-fifo", "live", "not-here"):
            with self.subTest(name=name):
                self.invoke("snapshot", *ROOTS, "--filters-from", name, "--stats", status=2)
        self.invoke("inspect", "--filters", "origin-link", status=2)

    def test_private_export_does_not_replace_or_follow_any_output(self):
        out = self.base / "out"
        out.mkdir()
        (out / "existing").write_bytes(b"keep")
        (out / "pointer").symlink_to("existing")
        (out / "dangling").symlink_to("must-not-exist")
        (out / "subdir").mkdir()
        (out / "alias").symlink_to("subdir")
        before = set(out.iterdir())
        for target in ("out/existing", "out/pointer", "out/dangling", "out/subdir",
                       "out/alias/escaped", "origin"):
            with self.subTest(target=target):
                self.invoke("inspect", "--filters", "origin", "--output", target, status=2)
        self.assertEqual(set(out.iterdir()), before)
        self.assertEqual(list((out / "subdir").iterdir()), [])
        self.assertTrue((out / "pointer").is_symlink())
        self.assertTrue((out / "dangling").is_symlink())
        self.assertEqual((out / "existing").read_bytes(), b"keep")
        self.assertEqual((self.base / "origin").read_bytes(), self.origin)
        result = self.invoke("inspect", "--filters", "origin", "--output", "out/private", umask=0)
        self.assertEqual(result.stdout, b"")
        target = out / "private"
        self.assertTrue(stat.S_ISREG(target.lstat().st_mode))
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(target.read_bytes(), CANONICAL)


if __name__ == "__main__":
    unittest.main()

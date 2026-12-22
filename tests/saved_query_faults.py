"""Publication and corruption tests for the five offline query writers."""

import os
from pathlib import Path
import resource
import stat
import subprocess
import tempfile
import unittest

import chain as w


QUERIES = [
    ("inspect", "base"),
    ("links", "base"),
    ("growth", "base", "release"),
    ("explain", "--filters-from", "base", "tree/guide", "ignored"),
    ("verify", "base"),
    ("verify", "base", "delta", "--stream-steps"),
    ("verify", "--recording", "archive"),
]


class QueryFaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-private-query-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "reports"
        self.out.mkdir()
        before = w.inventory(700)
        after = w.update(before, w.RAW, puts={w.FRESH: w.file(b"new guide")})
        # The alpha graph and over a full output buffer of inventory are
        # available before the checksum on the last zulu entry is validated.
        base, delta = w.snapshot(before)[0], w.patch(before, after)
        (self.home / "archive").mkdir()
        self.files = {
            "base": base,
            "release": w.snapshot(after)[0],
            "bad": base.replace(b'"mode":"0640"', b'"mode":"0600"', 1),
            "delta": delta,
            "bad-delta": delta + b"\n",
            "archive/base.pq": base,
            "archive/step-00000000000000000007.delta": delta,
        }
        self.assertNotEqual(base, self.files["bad"])
        for name, data in self.files.items():
            (self.home / name).write_bytes(data)

    def tearDown(self):
        for name, data in self.files.items():
            self.assertEqual((self.home / name).read_bytes(), data, name)

    def invoke(self, args, path=None, status=0, limit=None):
        def restrict():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        flags = [] if path is None else ["--output", path]
        p = subprocess.run([w.CLI, *args, *flags], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=15, preexec_fn=restrict if limit is not None else None)
        self.assertEqual(p.returncode, status, (args, path, p.stderr[:500]))
        if status:
            self.assertTrue(p.stderr, args)
        if status or path is not None:
            self.assertEqual(p.stdout, b"", args)
        return p.stdout

    def test_late_errors_do_not_publish_or_leak_intermediate_rows(self):
        for args in (("inspect", "bad"), ("inspect", "bad", "--label", "alpha"),
                     ("inspect", "bad", "--summary"), ("inspect", "bad", "--largest", "3"),
                     ("links", "bad", "--label", "alpha"), ("links", "bad", "--summary"),
                     ("growth", "bad", "release"), ("growth", "release", "bad"),
                     ("verify", "bad"), ("verify", "base", "bad-delta"),
                     ("verify", "base", "bad-delta", "--stream-steps"),
                     ("explain", "--filters-from", "bad", "docs"),
                     ("explain", "valid", "../oops")):
            with self.subTest(args=args):
                self.invoke(args, status=2)
                self.invoke(args, "reports/failed", status=2)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_exact_final_length_and_one_byte_short(self):
        for i, args in enumerate(QUERIES):
            with self.subTest(args=args):
                data = self.invoke(args)
                self.assertTrue(data)
                path = self.out / str(i)
                prior = set(self.out.iterdir())
                self.invoke(args, path, status=2, limit=len(data) - 1)
                self.assertEqual(set(self.out.iterdir()), prior)
                self.invoke(args, path, limit=len(data))
                self.assertEqual(set(self.out.iterdir()), prior | {path})
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)

    def test_existing_targets_symlinks_aliases_and_repeated_option(self):
        (self.home / "redirect").symlink_to("reports", target_is_directory=True)
        (self.home / "leaf").symlink_to("reports/unexpected")
        os.link(self.home / "base", self.home / "alias")
        for args in QUERIES:
            with self.subTest(args=args):
                for target in ("base", "alias", "leaf", "redirect/new", "reports"):
                    self.invoke(args, target, status=2)
                self.invoke((*args, "--output", "reports/a"), "reports/b", status=2)
                self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(os.readlink(self.home / "leaf"), "reports/unexpected")
        self.assertTrue((self.home / "alias").samefile(self.home / "base"))


if __name__ == "__main__":
    unittest.main()

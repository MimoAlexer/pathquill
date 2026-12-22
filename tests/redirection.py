"""Redirections must leave generated manifests and visited input files intact."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(sys.argv.pop(1)).resolve()


class Redirection(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-redirect-")
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.tree = self.home / "tree"
        self.tree.mkdir()
        self.item = self.tree / "item"
        self.item.write_bytes(b"original")
        self.root = "--root=src=tree"
        self.saved = self.home / "before"
        self.call("snapshot", self.root, "--output", "before")
        self.item.write_bytes(b"different")
        self.call("snapshot", self.root, "--output", "after")
        self.call("delta", "before", "after", "--output", "step")
        self.call("inspect", "before", "--filters", "--output", "policy")

    def call(self, *args, expected=0, **streams):
        options = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **streams}
        p = subprocess.run([CLI, *args], stdin=subprocess.DEVNULL, cwd=self.home,
                           timeout=10, **options)
        self.assertEqual(p.returncode, expected, (args, p.stdout, p.stderr))
        return p

    def assert_protected(self, path, args, channel, alias=False):
        before = path.read_bytes()
        if alias:
            other = self.home / ("alias-" + channel + "-" + path.name)
            if not other.exists():
                os.link(path, other)
            path = other
        with path.open("ab") as sink:
            results = self.call(*args, expected=2, **{channel: sink})
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(results.stdout)
        if channel == "stdout":
            self.assertTrue(results.stderr)
        self.assertFalse((self.home / "new").exists())
        self.assertFalse(list(self.home.glob(".pathquill-*.tmp")))

    def test_explicit_input_inodes_are_protected(self):
        for name, args in [
            ("before", ("check", "before", self.root, "--checkpoint", "new")),
            ("before", ("watch", "--from", "before", self.root, "--checkpoint", "new",
                        "--debounce-ms", "0", "--scans", "1")),
            ("before", ("watch", "--from", "before", self.root, "--delta-output", "new",
                        "--debounce-ms", "0", "--scans", "1")),
            ("before", ("inspect", "before")),
            ("before", ("links", "before", "--summary")),
            ("before", ("duplicates", "before", "--summary")),
            ("before", ("verify", "before")),
            ("after", ("diff", "before", "after")),
            ("before", ("growth", "before", "after")),
            ("after", ("growth", "before", "after")),
            ("after", ("delta", "before", "after")),
            ("step", ("replay", "before", "step")),
            ("step", ("check", "before", "--step", "step", self.root)),
            ("step", ("watch", "--from", "before", "--step=step", self.root, "--scans", "1")),
            ("step", ("verify", "before", "step")),
            ("step", ("squash", "before", "step")),
            ("policy", ("snapshot", self.root, "--filters-from", "policy", "--stats")),
            ("before", ("snapshot", self.root, "--filters-from", "before", "--stats")),
        ]:
            for channel in ("stderr", "stdout"):
                for alias in (False, True):
                    with self.subTest(name=name, args=args, channel=channel, alias=alias):
                        self.assert_protected(self.home / name, args, channel, alias)

    def test_live_collisions_do_not_append_diagnostics(self):
        for channel in ("stderr", "stdout"):
            for alias in (False, True):
                with self.subTest(channel=channel, alias=alias):
                    self.assert_protected(self.item, ("snapshot", self.root, "--stats",
                                                      "--output", "new"), channel, alias)
        with self.item.open("ab") as sink:
            self.call("snapshot", self.root, stdout=sink, stderr=sink, expected=2)
        self.assertEqual(self.item.read_bytes(), b"different")

    def test_early_errors_cannot_clobber_later_saved_inputs(self):
        for args in [("diff", "missing", "after"),
                     ("replay", "missing", "step"),
                     ("check", "before", self.root, "--filters-from", "missing")]:
            with self.subTest(args=args):
                name = args[-1] if args[0] != "check" else "before"
                self.assert_protected(self.home / name, args, "stderr", alias=True)

    def test_broken_ready_pipe_prevents_checkpoint(self):
        read_end, write_end = os.pipe()
        os.close(read_end)
        with os.fdopen(write_end, "wb") as sink:
            result = self.call("watch", self.root, "--scans", "1", "--checkpoint",
                               "new", stderr=sink, expected=2)
        self.assertFalse(result.stdout)
        self.assertFalse((self.home / "new").exists())

    def test_unrelated_files_still_work(self):
        with (self.home / "out").open("ab") as out, (self.home / "err").open("ab") as err:
            self.call("watch", self.root, "--scans", "1", "--from", "before",
                      "--debounce-ms", "0", "--checkpoint", "new", stdout=out, stderr=err)
        self.assertEqual((self.home / "err").read_bytes(), b"pathquill: ready\n")
        self.assertIn(b'"event":"modified"', (self.home / "out").read_bytes())
        self.assertEqual((self.home / "new").read_bytes(), (self.home / "after").read_bytes())


if __name__ == "__main__":
    unittest.main()

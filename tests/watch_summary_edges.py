"""Boundary arithmetic and failed watch summary delivery using a synthetic baseline."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1)).resolve(strict=True)
MAX = 2**64 - 1


def line(row):
    return json.dumps(row, separators=(",", ":")).encode() + b"\n"


def baseline(last=1):
    sizes = (MAX // 2, MAX // 2, last)
    header = dict(schema="pathquill.snapshot.v1", roots=["app"], include=[], exclude=[], entries=3)
    data = b"".join(line(dict(root="app", path=name, kind="file", mode="0644", size=n, sha256="a"*64))
                    for name, n in zip(("late", "other", "z"), sizes))
    return line(dict(header, sha256=hashlib.sha256(line(header) + data).hexdigest())) + data


class WatchEdges(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-watch-edge-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.base = self.home / "base"
        self.base.write_bytes(baseline())
        (self.home / "tree").mkdir()
        (self.home / "tree/a").write_bytes(b"x")
        self.args = [CLI, "watch", "--root", "app=tree", "--from", "base", "--scans", "1",
                     "--debounce-ms", "0", "--stats", "--check", "--summary"]

    def test_one_early_addition_and_three_late_removals_at_uint64_max(self):
        p = subprocess.run(self.args, cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual(p.returncode, 1, p.stderr)
        expected = dict(schema="pathquill.summary.v1", scan=1, root="app", changes=4,
                        added=1, removed=3, modified=0, replaced=0, moved=0,
                        files_before=3, files_after=1, bytes_before=MAX, bytes_after=1,
                        bytes_delta=1-MAX)
        self.assertEqual(p.stdout, line(expected))
        self.assertEqual(json.loads(p.stderr)["scan"], 1)

    def test_unrepresentable_baseline_has_no_metrics_or_publication(self):
        self.base.write_bytes(baseline(2))
        target = self.home / "saved"
        p = subprocess.run([*self.args, "--checkpoint", target], cwd=self.home,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""))
        self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        self.assertIn(b"64-bit summary limit", p.stderr)
        self.assertFalse(target.exists())
        # Reducing just the reporting scope makes the counters representable.
        q = subprocess.run([*self.args, "--only", "a", "--checkpoint", target], cwd=self.home,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual(q.returncode, 1, q.stderr)
        self.assertEqual(json.loads(q.stdout)["changes"], 1)
        self.assertTrue(target.is_file())

    def test_unreadable_report_pipe_prevents_publication(self):
        for flag in ("--checkpoint", "--delta-output"):
            with self.subTest(flag=flag):
                target = self.home / "result"
                rd, wr = os.pipe()
                os.close(rd)
                with os.fdopen(wr, "wb") as closed:
                    p = subprocess.run([*self.args, flag, target], cwd=self.home, timeout=10,
                                       stdin=subprocess.DEVNULL, stdout=closed, stderr=subprocess.PIPE)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertFalse(target.exists())
                self.assertEqual(self.base.read_bytes(), baseline())


if __name__ == "__main__":
    unittest.main()

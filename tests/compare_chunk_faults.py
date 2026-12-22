"""Anonymous capture and private publication faults for batched compare."""

import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import unittest


CLI, READ, REWIND = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
del sys.argv[1:4]
PAIR = ("compare", "--left", "r=left", "--right", "r=right", "--moves", "--check")
CHUNK = ("--chunk-entries", "128")
DEST = ("--output", "saved/report")


class ChunkPublication(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="pq-pair-")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name in ("left", "right", "saved"):
            (self.home / name).mkdir()
        (self.home / "left/old").write_bytes(b"value")
        (self.home / "right/new").write_bytes(b"value")
        self.target = self.home / "saved/report"

    def invoke(self, binary, *extra, limit=None, **env):
        def cap():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

        return subprocess.run([binary, *PAIR, *extra], cwd=self.home,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              preexec_fn=cap if limit is not None else None,
                              env=dict(os.environ, **env), timeout=15)

    def refused(self, binary, *args, **kwargs):
        p = self.invoke(binary, "--stats", *args, **kwargs)
        self.assertEqual((p.returncode, p.stdout), (2, b""), p.stderr)
        self.assertTrue(p.stderr)
        self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        self.assertEqual(list(self.target.parent.iterdir()), [])
        return p.stderr

    def test_missing_or_invalid_batch_destination(self):
        for args in (CHUNK, (*CHUNK, *CHUNK, *DEST), ("--chunk-entries=0", *DEST),
                     ("--chunk-entries=1000001", *DEST), (*CHUNK, "--output", "left/bad"),
                     (*CHUNK, "--output", "right/bad")):
            with self.subTest(args=args):
                self.refused(CLI, *args)
        for side in ("left", "right"):
            self.assertFalse((self.home / side / "bad").exists())

    def test_right_io_error_keeps_first_capture_private(self):
        (self.home / "right/new").write_bytes(b"PQFIX:io:1\nunreadable")
        self.refused(READ, *CHUNK, *DEST)

    def test_all_rewinds_through_move_confirmation(self):
        # Two sorted-run passes per side, two inventory opens, two
        # sorted move files and two rewinds for the final comparison.
        for index in range(1, 11):
            with self.subTest(rewind=index):
                self.refused(REWIND, *CHUNK, *DEST, PATHQUILL_TEST_REWIND=str(index))
        result = self.invoke(REWIND, *CHUNK, *DEST, PATHQUILL_TEST_REWIND="11")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b"", b""))
        self.assertIn(b'"event":"moved"', self.target.read_bytes())

    def test_silent_changes_in_either_capture_or_confirmation(self):
        for kind in ("run", "snapshot"):
            for read in range(1, 5):
                with self.subTest(kind=kind, read=read):
                    err = self.refused(READ, *CHUNK, *DEST,
                                       PATHQUILL_TEST_TEMP_KIND=kind,
                                       PATHQUILL_TEST_CHUNK_READ=str(read))
                    self.assertIn(b"data changed" if kind == "run" else b"checksum", err)

    def test_report_fails_one_byte_short_after_both_inventories_fit(self):
        for side in ("left", "right"):
            for i in range(256):
                (self.home / side / f"item-{i:03}").write_bytes(side.encode())
        expected = self.invoke(CLI)
        self.assertEqual(expected.returncode, 1)
        cap = len(expected.stdout) - 1
        for side in ("left", "right"):
            one = subprocess.run([CLI, "snapshot", "--root", f"r={side}"], cwd=self.home,
                                 stdout=subprocess.PIPE, timeout=15, check=True)
            self.assertLess(len(one.stdout), cap)
        self.refused(CLI, *CHUNK, *DEST, limit=cap)
        exact = self.invoke(CLI, *CHUNK, *DEST, limit=cap + 1)
        self.assertEqual((exact.returncode, exact.stdout, exact.stderr), (1, b"", b""))
        self.assertEqual(self.target.read_bytes(), expected.stdout)


if __name__ == "__main__":
    unittest.main()

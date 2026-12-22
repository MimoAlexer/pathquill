"""A metrics sink can delay reporting, but the completed observation keeps its timestamp."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1)).resolve(strict=True)


class WatchBackpressure(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pq-stall-")
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)
        (self.home / "tree").mkdir()
        self.note = self.home / "tree" / "note"
        self.note.write_bytes(b"old")
        init = subprocess.run([CLI, "snapshot", "--root", "app=tree", "--output", "base"],
                              cwd=self.home, capture_output=True, timeout=10)
        self.assertEqual(init.returncode, 0, init.stderr)

    def blocked_metrics(self, *extra, scans=2, code=2):
        # Leave enough room for exactly the first atomic metrics write.
        # The second poll completes promptly, but its report cannot finish
        # until we free the pipe after more than one quiet interval.
        rd, wr = os.pipe()
        spare = 300
        padding = b"." * (fcntl.fcntl(wr, getattr(fcntl, "F_GETPIPE_SZ", 1032)) - spare)
        command = [CLI, "watch", "--root", "app=tree", "--stats", "--from", "base",
                   "--interval-ms", "45", "--debounce-ms", "600", "--scans", str(scans),
                   "--checkpoint", "end", *extra]
        with os.fdopen(rd, "rb", buffering=0) as reader, os.fdopen(wr, "wb", buffering=0) as writer:
            self.assertEqual(writer.write(padding), len(padding))
            p = subprocess.Popen(command, cwd=self.home, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=writer)
            writer.close()
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    p.wait(timeout=1.0)
                self.assertFalse((self.home / "end").exists())
                left = len(padding)
                while left:
                    chunk = reader.read(min(left, 65536))
                    self.assertTrue(chunk)
                    self.assertEqual(chunk, b"." * len(chunk))
                    left -= len(chunk)
                out, _ = p.communicate(timeout=8)
                lines = reader.read().splitlines(keepends=True)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=4)
                p.stdout.close()
        self.assertGreaterEqual(len(lines), 2, lines)
        self.assertLessEqual(len(lines[0]), spare)
        self.assertGreater(len(lines[0]) + len(lines[1]), spare)
        self.assertEqual((p.returncode, out), (code, b""), lines)
        if code == 2:
            self.assertIn(b"unsettled", lines.pop())
        self.assertEqual([json.loads(row)["scan"] for row in lines], list(range(1, scans + 1)))
        self.assertEqual((self.home / "end").exists(), code == 0)

    def test_metrics_stall_cannot_settle_a_pending_path(self):
        self.note.write_bytes(b"changed")
        self.blocked_metrics()

    def test_metrics_stall_cannot_expire_a_maximum_deadline(self):
        self.note.write_bytes(b"changed")
        self.blocked_metrics("--max-delay-ms", "500")

    def test_idle_period_ends_only_after_an_observation_at_the_deadline(self):
        self.blocked_metrics("--idle-ms", "500", scans=3, code=0)


if __name__ == "__main__":
    unittest.main()

"""Watch stop limits, failed publication and one deliberately slow scanner."""

import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1)).resolve(strict=True)
SLOW = Path(sys.argv.pop(1)).resolve(strict=True)
MAX = (1 << 64) - 1
ROOT = ("--root", "app=root")


class WatchBoundsFaults(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-watch-deadlines-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        (self.home / "root").mkdir()
        self.live = self.home / "root/version"
        self.live.write_bytes(b"original")
        self.run_cli("snapshot", *ROOT, "--output", "base.pq")
        self.original = (self.home / "base.pq").read_bytes()
        self.live.write_bytes(b"current")

    def run_cli(self, *args, status=0):
        p = subprocess.run([CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=8)
        self.assertEqual(p.returncode, status, (args, p.stderr))
        if status == 2:
            self.assertEqual(p.stdout, b"")
            self.assertTrue(p.stderr)
        self.assertTrue((self.home / "base.pq").is_file())
        return p

    def test_reject_out_of_range_duplicate_and_incompatible_options(self):
        for flag, top in (("--duration-ms", 86400000), ("--max-events", MAX)):
            for value in ("", "-1", "+2", "0", "1.5", "0x23", str(top + 1)):
                self.run_cli("watch", *ROOT, "--scans=1", flag + "=" + value,
                             "--checkpoint", "bad.pq", status=2)
            self.run_cli("watch", *ROOT, "--scans=1", flag, "2", flag + "=1", status=2)
            self.run_cli("watch", *ROOT, "--scans=1", flag, status=2)
            self.run_cli("snapshot", *ROOT, flag, "1", status=2)
            self.run_cli("check", "base.pq", *ROOT, flag, "1", status=2)
        self.run_cli("watch", *ROOT, "--scans=1", "--max-events", "1", "--until-change", status=2)
        self.assertFalse((self.home / "bad.pq").exists())
        self.assertEqual((self.home / "base.pq").read_bytes(), self.original)

    def test_duration_never_forces_a_pending_edit_into_a_save(self):
        args = ("watch", *ROOT, "--from", "base.pq", "--duration-ms=40",
                "--max-events=1", "--debounce-ms=5000", "--interval-ms=60000",
                "--event", "added", "--check")
        self.assertEqual(self.run_cli(*args).stdout, b"")
        for mode in ("--checkpoint", "--delta-output"):
            p = self.run_cli(*args, mode, "pending", status=2)
            self.assertIn(b"unsettled", p.stderr)
            self.assertFalse((self.home / "pending").exists())
        session = self.home / "session"
        session.mkdir()
        p = self.run_cli(*args, "--record-steps", "session", status=2)
        self.assertIn(b"unsettled", p.stderr)
        self.assertEqual({f.name: f.read_bytes() for f in session.iterdir()}, {"base.pq": self.original})

    def test_in_flight_poll_finishes_after_the_deadline(self):
        # The test-only read wrapper blocks when the second scan reaches
        # its marker. Hold it until after the deadline, then let it finish.
        command = [SLOW, "watch", *ROOT, "--stats", "--check", "--interval-ms=250",
                   "--duration-ms=1100", "--debounce-ms=0", "--scans=4",
                   "--checkpoint", "finished.pq"]
        with subprocess.Popen(command, cwd=self.home, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 5)[0])
                self.assertEqual(json.loads(p.stderr.readline())["scan"], 1)
                self.live.write_bytes(b"PQFIX:pause\nnew version\n")
                self.assertTrue(select.select([p.stderr], [], [], 5)[0])
                self.assertEqual(p.stderr.readline(), b"scan paused\n")
                with self.assertRaises(subprocess.TimeoutExpired):
                    p.wait(timeout=1.15)
                stdout, stderr = p.communicate(b"g", timeout=5)
                self.assertEqual(p.returncode, 1, stderr)
                self.assertEqual(json.loads(stderr)["scan"], 2)
                row = json.loads(stdout)
                self.assertEqual((row["scan"], row["event"], row["path"]), (2, "modified", "version"))
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        self.assertEqual((self.home / "finished.pq").read_bytes(), self.run_cli("snapshot", *ROOT).stdout)


if __name__ == "__main__":
    unittest.main()

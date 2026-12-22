"""Paired live scan safety, output placement and failure boundaries."""

import array
import fcntl
import json
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest


CLI = Path(sys.argv.pop(1)).resolve(strict=True)
PAUSE = Path(sys.argv.pop(1)).resolve(strict=True)
SIDES = ("--left", "site=old", "--right", "site=new")
DEST = ("--output", "saved/review")


class CompareFaults(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-compare-fault-")
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.saved = self.home / "saved"
        self.saved.mkdir()
        self.target = self.saved / "review"
        for side in ("old", "new"):
            (self.home / side / "excluded").mkdir(parents=True)
            (self.home / side / "page").write_bytes(side.encode())

    def refuse(self, *args, binary=CLI, preexec=None):
        result = subprocess.run([binary, "compare", *args], cwd=self.home,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                preexec_fn=preexec, timeout=10)
        self.assertEqual((result.returncode, result.stdout), (2, b""), (args, result.stderr))
        self.assertTrue(result.stderr)
        self.assertNotIn(b"pathquill.scan.v1", result.stderr)
        self.assertEqual(list(self.saved.iterdir()), [])

    def test_bindings_and_scope(self):
        (self.home / "policy").write_bytes(b'{"schema":"pathquill.filters.v1","include":[],"exclude":[]}\n')
        for args in ((), SIDES[:2], SIDES[2:], (*SIDES, "--left", "site=new"),
                     (*SIDES, "--right", "site=old"), (*SIDES, "--root", "site=old"),
                     ("--left=site=old", "--right=other=new"), ("--left", "bad/label=old", *SIDES[2:]),
                     ("--left=", *SIDES[2:]), (*SIDES, "unexpected"),
                     (*SIDES, "--event", "moved"), (*SIDES, "--label", "missing"),
                     (*SIDES, "--filters-from", "policy", "--exclude", "cache"),
                     (*SIDES, "--from", "old"), (*SIDES, "--checkpoint", "bad"),
                     (*SIDES, "--delta-output", "bad"), (*SIDES, "--stream-steps"),
                     (*SIDES, "--jobs=0"), (*SIDES, "--stats", "--stats")):
            with self.subTest(args=args):
                self.refuse(*args, *DEST)

    def test_neither_side_may_contain_the_report(self):
        (self.home / "alias").symlink_to("saved")
        (self.home / "existing").write_bytes(b"keep")
        (self.home / "link").symlink_to("absent")
        for target in ("old/bad", "new/bad", "new/excluded/bad", "old/excluded/bad",
                       "old/excluded/../bad", "alias/bad", "existing", "link"):
            self.refuse(*SIDES, "--exclude", "excluded", "--stats", "--output", target)
        for side in ("old", "new"):
            self.assertEqual({p.name for p in (self.home / side).iterdir()}, {"excluded", "page"})
            self.assertEqual(list((self.home / side / "excluded").iterdir()), [])
        self.assertEqual((self.home / "existing").read_bytes(), b"keep")
        self.assertEqual(os.readlink(self.home / "link"), "absent")

    def test_root_and_intermediate_symlinks_are_rejected(self):
        (self.home / "via").symlink_to("old")
        for path in ("via", "via/excluded", "missing", "new/page"):
            self.refuse("--left", f"site={path}", *SIDES[2:], "--stats", *DEST)
            self.refuse(*SIDES[:2], "--right", f"site={path}", "--stats", *DEST)

    def test_failed_second_scan_withholds_both_metrics_and_report(self):
        (self.home / "new/page").write_bytes(b"PQFIX:io:1\nsimulated failure")
        self.refuse(*SIDES, "--stats", "--summary", *DEST, binary=PAUSE)

    def test_one_byte_short(self):
        ref = subprocess.run([CLI, "compare", *SIDES], cwd=self.home, capture_output=True,
                             stdin=subprocess.DEVNULL, timeout=10, check=True)
        limit = len(ref.stdout) - 1
        self.assertGreater(limit, 0)

        def constrain():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        self.refuse(*SIDES, *DEST, preexec=constrain)

    def test_redirected_reports_cannot_modify_either_input(self):
        for side in ("old", "new"):
            target = self.home / side / "page"
            for stream in ("stdout", "stderr"):
                with target.open("ab") as sink:
                    streams = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    streams[stream] = sink
                    child = subprocess.run([CLI, "compare", *SIDES, "--stats"], cwd=self.home,
                                           stdin=subprocess.DEVNULL, timeout=10, **streams)
                self.assertEqual(child.returncode, 2)
                self.assertEqual(target.read_bytes(), side.encode())

    def finish(self, child):
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)

    def swap(self, side):
        path = self.home / side
        path.rename(self.home / "retired")
        path.mkdir()
        (path / "page").write_bytes(b"substitute")

    def paused_scan(self, paused, other, *output):
        (self.home / paused / "page").write_bytes(b"PQFIX:pause\nwait")
        command = [PAUSE, "compare", *SIDES, "--stats", *output]
        with subprocess.Popen(command, cwd=self.home, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                self.assertTrue(select.select([child.stderr], [], [], 10)[0])
                self.assertEqual(child.stderr.readline(), b"scan paused\n")
                self.swap(other)
                data, err = child.communicate(input=b"g", timeout=10)
            finally:
                self.finish(child)
        self.assertEqual((child.returncode, data), (2, b""), err)
        self.assertNotIn(b"pathquill.scan.v1", err)
        self.assertEqual(list(self.saved.iterdir()), [])

    def test_right_bound_before_left_reads(self):
        self.paused_scan("old", "new", *DEST)

    def test_left_rechecked_when_right_finishes(self):
        self.paused_scan("new", "old")

    def blocked_metrics(self, side, *output):
        # One atomic scan row fits. The second waits for the reader.
        rd, wr = os.pipe()
        count = array.array("i", [0])
        padding = b"." * (fcntl.fcntl(wr, getattr(fcntl, "F_GETPIPE_SZ", 1032)) - 300)
        cmd = [CLI, "compare", *SIDES, "--stats", *output]
        with os.fdopen(rd, "rb", buffering=0) as reader, os.fdopen(wr, "wb", buffering=0) as writer:
            self.assertEqual(writer.write(padding), len(padding))
            child = subprocess.Popen(cmd, cwd=self.home, stdin=subprocess.DEVNULL,
                                     stderr=writer, stdout=subprocess.PIPE)
            writer.close()
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    fcntl.ioctl(rd, termios.FIONREAD, count)
                    if count[0] > len(padding):
                        break
                    self.assertIsNone(child.poll())
                    select.select([child.stdout], [], [], 0.01)
                self.assertGreater(count[0], len(padding))
                self.assertFalse(self.target.exists())
                self.swap(side)
                self.assertEqual(reader.read(len(padding)), padding)
                data, _ = child.communicate(timeout=10)
                lines = reader.read().splitlines()
            finally:
                self.finish(child)
                child.stdout.close()
        self.assertEqual((child.returncode, data), (2, b""), lines)
        self.assertEqual([json.loads(line)["scan"] for line in lines[:2]], [1, 2])
        self.assertEqual(list(self.saved.iterdir()), [])

    def test_batched_metrics_recheck_left_and_output(self):
        self.blocked_metrics("old", *DEST, "--chunk-entries", "1")

    def test_batched_right_replacement_during_left_walk(self):
        self.paused_scan("old", "new", *DEST, "--chunk-entries", "1")

    def test_left_swap_during_metrics_blocks_stdout(self):
        self.blocked_metrics("old")

    def test_right_swap_during_metrics_blocks_publication(self):
        self.blocked_metrics("new", *DEST)


if __name__ == "__main__":
    unittest.main()

"""Forced retry, short-write, descriptor and scratch data checks on private fixtures."""

import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import unittest


CLI, READ, REWIND = [Path(arg).resolve(strict=True) for arg in sys.argv[1:4]]
del sys.argv[1:4]
ROOTS = ("--root", "z=right", "--root", "a=left")


class Scratch(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-chunk-fault-")
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.out = self.home / "out"
        for part in ("left", "right", "out"):
            (self.home / part).mkdir()
        (self.home / "left/first").write_bytes(b"alpha")
        (self.home / "left/second").write_bytes(b"beta")
        self.number = 0

    def ordinary(self):
        p = subprocess.run([CLI, "snapshot", *ROOTS], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=15)
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return p.stdout

    def attempt(self, binary, *args, code=2, env=None, file_limit=None, descriptors=None):
        self.number += 1
        target = self.out / f"test-{self.number}"
        initial = set(self.out.iterdir())
        command = [binary, "snapshot", *ROOTS, "--chunk-entries", "1", "--output", target, *args]

        def limits():
            if file_limit is not None:
                resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
            if descriptors is not None:
                resource.setrlimit(resource.RLIMIT_NOFILE, (descriptors, descriptors))

        p = subprocess.run(command, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=20, preexec_fn=limits, env=dict(os.environ, **(env or {})))
        self.assertEqual((p.returncode, p.stdout), (code, b""), p.stderr)
        if code == 2:
            self.assertTrue(p.stderr)
            self.assertEqual(set(self.out.iterdir()), initial)
        else:
            self.assertEqual(set(self.out.iterdir()), initial | {target})
            self.assertEqual(target.read_bytes(), self.ordinary())
        return p.stderr

    def test_short_reads_restart_all_batches_and_budgets(self):
        # Two files in root a have already been spilled and merged before
        # root z can fail. The retry must not retain either stale entry.
        last = self.home / "right/last"
        last.write_bytes(b"PQFIX:short:2\nfinal")
        budget = len(last.read_bytes()) + 9
        flags = ("--jobs", "2", "--stats", "--limit-entries", "3", "--limit-bytes", str(budget))
        stats = json.loads(self.attempt(READ, *flags, code=0))
        self.assertEqual((stats["entries"], stats["retries"], stats["bytes_hashed"]), (3, 2, budget))
        last.write_bytes(b"PQFIX:short:3\nfinal")
        self.assertNotIn(b"pathquill.scan.v1", self.attempt(READ, *flags))

    def test_forced_io_and_integrity_errors_during_merge_and_publication(self):
        # With two one-entry runs, the first two reads are the merge inputs.
        # Read 3 hashes and validates the sorted result. Read 4 emits it.
        for fixture, variable in [(READ, "PATHQUILL_TEST_CHUNK_READ"),
                                  (REWIND, "PATHQUILL_TEST_REWIND")]:
            for index in (1, 2, 3, 4, 5):
                with self.subTest(fixture=fixture, index=index):
                    err = self.attempt(fixture, env={variable: str(index)},
                                       code=0 if index == 5 else 2)
                    if fixture == READ and index < 5:
                        self.assertIn(b"temporary snapshot data changed", err)
            self.attempt(CLI, code=0, env={variable: "1"})

    def test_short_scratch_and_final_writes_leave_no_outputs(self):
        size = len(self.ordinary())
        self.attempt(CLI, file_limit=40)
        self.attempt(CLI, file_limit=size - 1)
        self.attempt(CLI, file_limit=size, code=0)

    def test_many_chunks_fit_a_small_descriptor_budget(self):
        for index in reversed(range(513)):
            (self.home / "right" / f"extra-{index:04}").write_bytes(b"")
        self.attempt(CLI, code=0, descriptors=24)


if __name__ == "__main__":
    unittest.main()

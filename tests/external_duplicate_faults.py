"""Late errors in saved duplicate queries, with and without sorted batches."""

import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest

import duplicates as d


READ, REWIND = (Path(arg).resolve(strict=True) for arg in sys.argv[1:3])
del sys.argv[1:3]
SAVE = ("--output", "out/report")
BATCH = ("--chunk-entries=1024",)


class DuplicateFaults(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-duplicate-runs-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.target = self.out / "report"
        self.input = self.home / "inventory"
        self.tree = d.fixed()
        self.original = d.seal(self.tree)
        self.input.write_bytes(self.original)
        self.expected = b"".join(map(d.line, d.expected(self.tree)[0]))

    def command(self, binary, *args):
        return [binary, "duplicates", "inventory", "--check", *args]

    def query(self, *args, binary=d.CLI, status=2, cap=None, **env):
        p = subprocess.run(self.command(binary, *args), stdin=subprocess.DEVNULL,
                           capture_output=True, cwd=self.home, timeout=15, preexec_fn=cap,
                           env=dict(os.environ, **env))
        self.assertEqual((p.returncode, p.stdout), (status, b""), (args, p.stderr))
        if status == 2:
            self.assertTrue(p.stderr)
            self.assertEqual(list(self.out.iterdir()), [])
        else:
            self.assertEqual(p.stderr, b"")

    def test_failed_rewinds_discard_staging(self):
        # Read sorted signatures, open counts, reread signatures, open
        # matching ordinals and finally revisit the original inventory.
        for index in range(1, 6):
            with self.subTest(index=index):
                self.query(*SAVE, *BATCH, binary=REWIND, PATHQUILL_TEST_REWIND=str(index))
        self.query(*SAVE, binary=REWIND, PATHQUILL_TEST_REWIND="1")
        self.query(*SAVE, *BATCH, binary=REWIND, PATHQUILL_TEST_REWIND="6", status=1)
        self.assertEqual(self.target.read_bytes(), self.expected)

    def test_each_scratch_file_is_checked(self):
        for kind, read in (("duplicates", 1), ("duplicates", 2), ("counts", 1), ("ordinal", 1)):
            with self.subTest(kind=kind, read=read):
                self.query(*SAVE, *BATCH, binary=READ, PATHQUILL_TEST_TEMP_KIND=kind,
                           PATHQUILL_TEST_CHUNK_READ=str(read))
        self.query(*SAVE, *BATCH, "--summary", binary=READ, PATHQUILL_TEST_TEMP_KIND="duplicates",
                   PATHQUILL_TEST_CHUNK_READ="1")

    def paused(self, batch, change_path):
        env = dict(os.environ, PATHQUILL_TEST_WAIT="5" if batch else "1")
        cmd = self.command(REWIND, *SAVE, *batch)
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdout=subprocess.PIPE, cwd=self.home, env=env) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 10)[0])
                self.assertEqual(p.stderr.readline(), b"rewind pending\n")
                self.assertFalse(self.target.exists())
                if change_path:
                    self.input.rename(self.home / "original")
                self.input.write_bytes(d.seal({}))
                out, err = p.communicate(input=b"g", timeout=15)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)
        self.assertEqual((p.returncode, out), (1 if change_path else 2, b""), err)
        if change_path:
            self.assertEqual(self.target.read_bytes(), self.expected)
        else:
            self.assertEqual(list(self.out.iterdir()), [])
            self.input.write_bytes(self.original)

    def test_same_path_new_file_still_uses_pinned_inventory(self):
        self.paused(BATCH, True)

    def test_same_descriptor_new_valid_contents_prevent_publication(self):
        self.paused((), False)
        self.paused(BATCH, False)

    def test_output_is_private_and_exact_even_at_write_limit(self):
        tree = {("alpha", f"data-{i:04d}.dat".encode()): d.file(b"same") for i in range(256)}
        self.input.write_bytes(d.seal(tree))
        rows = b"".join(map(d.line, d.expected(tree)[0]))
        for opts, limit, status in (((), len(rows) - 1, 2), (BATCH, 1, 2),
                                    (BATCH, len(rows) - 1, 2), (BATCH, len(rows), 1)):
            def cap():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
            self.query(*opts, *SAVE, cap=cap, status=status)
        self.assertEqual(self.target.read_bytes(), rows)

    def test_output_guards_invalid_options_and_corrupt_tail(self):
        (self.home / "alias").symlink_to("out")
        for batch in ((), BATCH):
            for target in ("alias/report", "inventory", "out"):
                self.query(*batch, "--output", target)
        for args in (BATCH, (*SAVE, *BATCH, *BATCH), (*SAVE, "--chunk-entries=0"),
                     (*SAVE, "--chunk-entries=1000001"), (*SAVE, *SAVE)):
            self.query(*args)
        self.assertEqual(self.input.read_bytes(), self.original)
        self.input.write_bytes(self.original[:-1])
        for batch in ((), BATCH):
            for flags in ((), ("--summary", "--label", "empty")):
                self.query(*SAVE, *batch, *flags)


if __name__ == "__main__":
    unittest.main()

"""Saved directory ordering and large file rankings under faults and ties."""

import os
from pathlib import Path
import resource
import select
import stat
import subprocess
import sys
import tempfile
import unittest

import growth as g  # Reads argv[1] as the path to the native executable.


READ, REWIND = (Path(arg).resolve(strict=True) for arg in sys.argv[1:3])
del sys.argv[1:3]
import inventory as inv

GROWTH = ("growth", "before", "after")
RANK = ("history", "before", "after", "before", "--most-changed", "1")
CHRONO = ("history", "before", "after", "before", "--transitions", "--order", "step")
FOOTPRINT = ("inspect", "before", "--summary", "--depth", "3", "--largest", "1")
INSPECT = ("inspect", "inventory", "--largest", "1")
SAVE = ("--output", "out/new")
CHUNK = ("--chunk-entries=1024",)


class OrderedReports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-ordered-reports-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.tree = {**inv.inventory(), **inv.ties()}
        self.tree["alpha", b"\tkey\n"] = inv.entry("file", inv.MAX_FILE)
        self.tree["zulu", b"\x01"] = inv.entry("file", inv.MAX_FILE)
        a, b = g.fixed()
        self.inputs = {"inventory": inv.seal(self.tree), "before": g.seal(a), "after": g.seal(b)}
        for name, data in self.inputs.items():
            (self.home / name).write_bytes(data)

    def tearDown(self):
        for name, data in self.inputs.items():
            self.assertEqual((self.home / name).read_bytes(), data)

    def query(self, *args, cli=g.CLI, status=2, cap=None, **env):
        def limits():
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))

        before = set(self.out.iterdir())
        proc = subprocess.run([cli, *args], env=dict(os.environ, **env),
                              cwd=self.home, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=12,
                              preexec_fn=limits if cap is not None else None)
        self.assertEqual((proc.returncode, proc.stdout), (status, b""), (args, proc.stderr))
        if status == 2:
            self.assertTrue(proc.stderr, args)
            self.assertEqual(set(self.out.iterdir()), before)
        else:
            self.assertEqual(proc.stderr, b"", args)

    def test_ranked_inventory_covers_zero_sizes_raw_names_mixed_kinds_and_interleaved_ties(self):
        for index, (batch, k, options) in enumerate((
                (1, 2, {}), (7, 61, {}), (17, 1000000, {}), (29, 63, {"high": 2}),
                (3, 11, {"low": 8, "high": 8}), (17, 9, {"labels": ("empty",)}),
                (1000000, 18, {"only": ("**/*.txt",), "omit": ("src/private",)}))):
            with self.subTest(batch=batch, k=k):
                target = self.out / f"saved {index}"
                args = ["inspect", "inventory", "--largest", str(k), "--chunk-entries", str(batch)]
                for name, flag in (("high", "--max-bytes"), ("low", "--min-bytes"),
                                   ("labels", "--label"), ("only", "--only"), ("omit", "--omit")):
                    values = options.get(name, ())
                    for value in values if isinstance(values, tuple) else (values,):
                        args.extend([flag, str(value)])
                expected = b"".join(map(inv.line, inv.reference(self.tree, largest=k, **options)))
                self.query(*args, "--output", target, status=0)
                self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(target.read_bytes(), expected)

    def test_corrupt_late_input_and_oversized_bucket_cannot_publish_earlier_groups(self):
        for name, data in self.inputs.items():
            (self.home / ("bad-" + name)).write_bytes(data + b"\n")
        _, _, overflow = g.arithmetic()
        (self.home / "over").write_bytes(g.seal(overflow))
        for args in (("growth", "bad-before", "after"), ("growth", "before", "bad-after"),
                     ("inspect", "bad-inventory", "--summary", "--depth", "2"),
                     ("inspect", "over", "--summary", "--depth", "1"),
                     ("inspect", "bad-inventory", "--largest", "3"), ("growth", "over", "after")):
            self.query(*args, "--chunk-entries", "1", *SAVE)

    def test_require_private_file_valid_batch_and_inventory_rank(self):
        for query in (GROWTH, INSPECT, FOOTPRINT, RANK, CHRONO):
            self.query(*query, *CHUNK)
            self.query(*query, *CHUNK, *CHUNK, *SAVE)
            for invalid in ("0", "1000001", "-1", "1a"):
                self.query(*query, "--chunk-entries", invalid, *SAVE)
            self.query(*query, *CHUNK, "--output", "before")
        for mode in ((), ("--filters",), ("--summary",), ("--kind", "file"),
                     ("--summary", "--largest", "1")):
            self.query("inspect", "inventory", *mode, *CHUNK, *SAVE)

    def test_final_run_verifies_even_beyond_the_cutoff(self):
        for query in (GROWTH, (*GROWTH, "--largest", "1"), INSPECT, FOOTPRINT, RANK, CHRONO):
            for fault in ("order", "order-tail"):
                with self.subTest(query=query, fault=fault):
                    self.query(*query, *CHUNK, *SAVE, cli=READ,
                               PATHQUILL_TEST_TEMP_KIND=fault, PATHQUILL_TEST_CHUNK_READ="1")
            self.query(*query, *CHUNK, *SAVE, cli=REWIND, PATHQUILL_TEST_REWIND="1")

    def test_intermediate_run_damage_and_disk_quota(self):
        for query in (GROWTH, INSPECT, FOOTPRINT, RANK, CHRONO):
            for read in range(1, 5):
                self.query(*query, "--chunk-entries=1", *SAVE, cli=READ,
                           PATHQUILL_TEST_TEMP_KIND="order", PATHQUILL_TEST_CHUNK_READ=str(read))
            self.query(*query, "--chunk-entries=1", *SAVE, cap=8)

    def test_another_writer_wins_before_the_last_read(self):
        with subprocess.Popen([REWIND, *INSPECT, *CHUNK, *SAVE], cwd=self.home,
                              env=dict(os.environ, PATHQUILL_TEST_WAIT="1"), stdin=subprocess.PIPE,
                              stderr=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                self.assertTrue(select.select([proc.stderr], [], [], 10)[0])
                self.assertEqual(proc.stderr.readline(), b"rewind pending\n")
                dest = self.out / "new"
                with dest.open("xb") as winner:
                    winner.write(b"first writer\n")
                out, err = proc.communicate(input=b"g", timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        self.assertEqual((proc.returncode, out), (2, b""), err)
        self.assertEqual(dest.read_bytes(), b"first writer\n")
        self.assertEqual(list(self.out.iterdir()), [dest])


if __name__ == "__main__":
    unittest.main()

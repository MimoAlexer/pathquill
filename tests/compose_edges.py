"""Exercise composition staging, range checksums and aggregate limits."""

import hashlib
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import unittest

from header_edge import FIELDS, inventory, line


CLI, READ, SEEK = (Path(name).resolve(strict=True) for name in sys.argv[1:4])
del sys.argv[1:4]


def snapshot(labels, n=2):
    header = dict(schema="pathquill.snapshot.v1", roots=sorted(labels), include=[], exclude=[],
                  entries=n * len(labels))
    body = b"".join(line(dict(root=name, path=f"p{i:05}", **FIELDS))
                    for name in sorted(labels) for i in range(n))
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body


class Staging(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-compose-edges-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.target = self.out / "saved"
        (self.home / "a").write_bytes(snapshot(["a"]))

    def attempt(self, *args, binary=CLI, code=2, env=None, descriptors=None, size=None, save=True):
        def limits():
            if descriptors:
                resource.setrlimit(resource.RLIMIT_NOFILE, (descriptors, descriptors))
            if size:
                resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))

        command = [binary, "compose", *args]
        if save:
            command += ["--output", self.target]
        p = subprocess.run(command, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=30, preexec_fn=limits, env=dict(os.environ, **(env or {})))
        self.assertEqual((p.returncode, p.stdout), (code, b""), p.stderr)
        self.assertEqual(list(self.out.iterdir()), [] if code else [self.target])
        if code:
            self.assertTrue(p.stderr)
        return p.stderr

    def test_a_single_stream_of_donors_fits_low_descriptor_budget(self):
        names = [f"unit-{i:03}" for i in reversed(range(96))]
        for name in names:
            (self.home / name).write_bytes(snapshot([name]))
        self.attempt(*names, descriptors=16, code=0)
        self.assertEqual(self.target.read_bytes(), snapshot(names))

    def test_both_private_passes_detect_damage_and_rewind_failures(self):
        for binary, flag in ((READ, "PATHQUILL_TEST_CHUNK_READ"), (SEEK, "PATHQUILL_TEST_REWIND")):
            for index in (1, 2):
                with self.subTest(flag=flag, index=index):
                    err = self.attempt("a", binary=binary, env={flag: str(index)})
                    if binary == READ:
                        self.assertIn(b"temporary data changed", err)
        self.attempt("a", code=0, env={"PATHQUILL_TEST_CHUNK_READ": "1", "PATHQUILL_TEST_REWIND": "1"})
        self.assertEqual(self.target.read_bytes(), snapshot(["a"]))

    def test_short_scratch_and_final_output_writes(self):
        expected = snapshot(["b", "f", "q"], 501)
        (self.home / "big").write_bytes(snapshot(["a", "f", "q"], 501))
        command = ("--rename", "a=b", "big")
        for limit in (1, 65535, 65536, 65537, len(expected) - 1):
            self.attempt(*command, size=limit)
        self.attempt(*command, size=len(expected), code=0)
        self.assertEqual(self.target.read_bytes(), expected)

    def test_renaming_at_the_exact_header_limit(self):
        inventory(9, self.home / "wide")
        for save in (False, True):
            err = self.attempt("wide", "--rename", "app=apps", save=save)
            self.assertIn(b"header too large", err)
        self.attempt("wide", code=0)
        self.assertEqual(self.target.read_bytes(), (self.home / "wide").read_bytes())

    def test_silent_input_diagnostic_collision(self):
        source = self.home / "a"
        (self.home / "bad").write_bytes(b"not a manifest")
        os.link(source, self.home / "alias")
        with (self.home / "alias").open("ab") as stream:
            p = subprocess.run([CLI, "compose", "bad", "a", "--output", self.target],
                               cwd=self.home, stdout=subprocess.PIPE, stderr=stream,
                               stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""))
        self.assertEqual(source.read_bytes(), snapshot(["a"]))
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

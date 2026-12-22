"""Pin the encoded delta threshold and force failures on both rereads."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI, FAULT = (Path(name).resolve(strict=True) for name in sys.argv[1:3])
del sys.argv[1:3]
LIMIT = 1024 * 1024
FIELDS = dict(kind="file", mode="0644", size=4, sha256=hashlib.sha256(b"data").hexdigest())


def line(row):
    return json.dumps(row, separators=(",", ":")).encode() + b"\n"


def seal(header, body):
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, digest


def snapshot(rows):
    return seal(dict(schema="pathquill.snapshot.v1", roots=["app"], include=[], exclude=[],
                     entries=len(rows)), b"".join(rows))


def fixture(size, base):
    # Fixed width names make it possible to place the line-ending of the
    # final operation exactly one byte below, at or above the threshold.
    example = line(dict(root="app", path="r00000000", op="put", **FIELDS))
    count, pad = divmod(size, len(example))
    names = [f"r{i:08d}" for i in range(count)]
    names[-1] += "x" * pad
    if len(names[-1]) > 255:
        raise ValueError("invalid test filename")
    target, digest = snapshot([line(dict(root="app", path=name, **FIELDS)) for name in names])
    body = b"".join(line(dict(root="app", path=name, op="put", **FIELDS)) for name in names)
    if len(body) != size:
        raise ValueError("wrong byte boundary")
    header = dict(schema="pathquill.delta.v1", base=base, target=digest, changes=count)
    return target, seal(header, body)[0]


class DeltaPasses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        box = tempfile.TemporaryDirectory(prefix="pq-rewind-")
        cls.addClassCleanup(box.cleanup)
        cls.home = Path(box.name)
        raw, base = snapshot([])
        (cls.home / "before").write_bytes(raw)
        cls.wanted = {}
        for offset in (-1, 0, 1):
            target, expected = fixture(LIMIT + offset, base)
            (cls.home / str(LIMIT + offset)).write_bytes(target)
            cls.wanted[offset] = expected

    def attempt(self, offset, ordinal, code=0, binary=FAULT, direct=False):
        with tempfile.TemporaryDirectory(dir=self.home) as out:
            path = Path(out) / "step"
            command = [binary, "delta", "before", str(LIMIT + offset)]
            if not direct:
                command += ["--output", path]
            p = subprocess.run(command, cwd=self.home,
                               env=dict(os.environ, PATHQUILL_TEST_REWIND=str(ordinal)),
                               capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
            self.assertEqual(p.returncode, code, (command, ordinal, p.stderr[:500]))
            if code == 2:
                self.assertTrue(p.stderr)
                self.assertFalse(p.stdout)
                self.assertEqual(list(Path(out).iterdir()), [])
                return
            self.assertFalse(p.stderr)
            if direct:
                self.assertEqual(list(Path(out).iterdir()), [])
                data = p.stdout
            else:
                self.assertFalse(p.stdout)
                self.assertEqual(list(Path(out).iterdir()), [path])
                data = path.read_bytes()
            self.assertTrue(data == self.wanted[offset], f"wrong delta for offset {offset}")

    def test_threshold_includes_lf_and_excludes_header(self):
        for offset in (-1, 0):
            self.attempt(offset, 1)
        self.attempt(1, 5)

    def test_rewind_failure_never_publishes(self):
        for ordinal in range(1, 5):
            with self.subTest(ordinal=ordinal):
                self.attempt(1, ordinal, code=2)

    def test_direct_output_and_production_are_independent_of_faults(self):
        self.attempt(1, 1, direct=True)
        self.attempt(1, 1, binary=CLI)


if __name__ == "__main__":
    unittest.main()

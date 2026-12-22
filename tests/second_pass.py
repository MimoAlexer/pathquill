"""Deterministic inter-pass edits to test the actual C++ snapshot reader."""

import hashlib
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

PROBE = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
             else "./build/reader_probe").resolve()


def line(record):
    return json.dumps(record, separators=(",", ":")).encode() + b"\n"


def inventory(mode):
    header = dict(schema="pathquill.snapshot.v1", roots=["a"], include=[], exclude=[], entries=1200)
    body = b"".join(line(dict(root="a", path=f"dir{i:05}", kind="dir", mode=mode))
                    for i in range(header["entries"]))
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, f"1200 {digest}\n".encode()


class SecondPass(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-secondpass-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "before"
        self.before, self.receipt = inventory("0750")
        self.after, _ = inventory("0755")
        self.path.write_bytes(self.before)

    def probe(self, modify, error=None):
        with subprocess.Popen([PROBE, self.path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, bufsize=0) as p:
            try:
                self.assertTrue(select.select([p.stdout], [], [], 5)[0])
                self.assertEqual(p.stdout.readline(), self.receipt)
                modify()
                out, err = p.communicate(b"continue\n", timeout=5)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        if error is None:
            self.assertEqual((p.returncode, out, err), (0, self.receipt, b""))
        else:
            self.assertEqual((p.returncode, out), (2, b""))
            self.assertIn(error, err)

    def test_replaced_path_does_not_switch_open_file(self):
        def substitute():
            self.path.rename(self.path.with_name("pinned"))
            self.path.write_bytes(self.after)
        self.probe(substitute)

    def test_in_place_different_valid_manifest_is_rejected(self):
        self.probe(lambda: self.path.write_bytes(self.after),
                   b"snapshot changed between comparison passes")

    def test_modified_body_with_stale_header_is_rejected(self):
        def mutate_last():
            head, last, _ = self.before.rsplit(b"\n", 2)
            self.path.write_bytes(head + b"\n" + last.replace(b'"0750"', b'"0755"') + b"\n")
        self.probe(mutate_last, b"snapshot checksum mismatch")

    def test_truncated_data_rejected_on_revisit(self):
        self.probe(lambda: self.path.write_bytes(self.before[:-1]), b"missing final newline")


if __name__ == "__main__":
    unittest.main(verbosity=2)

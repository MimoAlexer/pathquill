"""Run integrity, multipass input identity, prefix sorting and resource bounds."""

import hashlib
import json
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest

import stream_moves as model


CLI, READ, REWIND = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
del sys.argv[1:4]
DIFF = ("diff", "before", "after", "--moves", "--check")
BATCH = ("--chunk-entries", "32", "--output", "saved/result")


def snapshot(rows):
    header = dict(schema="pathquill.snapshot.v1", roots=sorted(rows), include=[], exclude=[],
                  entries=sum(len(root) for root in rows.values()))
    body = b"".join(model.line(dict(root=label, **model.raw("path", path), **model.fields(entry)))
                    for label, root in sorted(rows.items()) for path, entry in sorted(root.items()))
    digest = hashlib.sha256(model.line(header) + body).hexdigest()
    return model.line(dict(header, sha256=digest)) + body


class MoveFaults(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-pair-runs-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.saved = self.home / "saved"
        self.saved.mkdir()
        self.target = self.saved / "result"
        self.before, self.after = (self.home / p for p in ("before", "after"))
        self.before.write_bytes(snapshot({"a": {b"old": model.file(b"file", 0o4751)}}))
        self.after.write_bytes(snapshot({"a": {b"new": model.file(b"file", 0o641)}}))
        self.reference = self.invoke(CLI, *DIFF)

    def invoke(self, binary, *args, status=1, cap=None, **env):
        p = subprocess.run([binary, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, **env), preexec_fn=cap,
                           capture_output=True, timeout=30)
        self.assertEqual(p.returncode, status, (args, p.stderr))
        if status == 2:
            self.assertEqual((p.stdout, list(self.saved.iterdir())), (b"", []))
            self.assertTrue(p.stderr)
        else:
            self.assertEqual(p.stderr, b"")
        return p.stdout

    def test_both_temporary_streams_detect_silent_read_changes(self):
        for kind in ("signature", "pair"):
            for batch in (32, 1):
                with self.subTest(kind=kind, batch=batch):
                    self.invoke(READ, *DIFF, "--chunk-entries", str(batch), *BATCH[2:], status=2,
                                PATHQUILL_TEST_TEMP_KIND=kind, PATHQUILL_TEST_CHUNK_READ="1")

    def test_each_sort_and_inventory_rewind_before_publication(self):
        for index in range(1, 5):
            self.invoke(REWIND, *DIFF, *BATCH, status=2, PATHQUILL_TEST_REWIND=str(index))
        self.assertEqual(self.invoke(REWIND, *DIFF, *BATCH, PATHQUILL_TEST_REWIND="5"), b"")
        self.assertEqual(self.target.read_bytes(), self.reference)
        row = json.loads(self.reference)
        self.assertEqual((row["before"]["mode"], row["after"]["mode"]), ("4751", "0641"))

    def paused(self, action, ordinal, code):
        cmd = [REWIND, *DIFF, *BATCH]
        env = dict(os.environ, PATHQUILL_TEST_WAIT=str(ordinal))
        with subprocess.Popen(cmd, cwd=self.home, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 10)[0])
                self.assertEqual(p.stderr.readline(), b"rewind pending\n")
                self.assertFalse(self.target.exists())
                action()
                out, err = p.communicate(input=b"g", timeout=10)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)
        self.assertEqual((p.returncode, out), (code, b""), err)
        if code == 2:
            self.assertTrue(err)
            self.assertEqual(list(self.saved.iterdir()), [])
        else:
            self.assertEqual(err, b"")
            self.assertEqual(self.target.read_bytes(), self.reference)

    def test_path_replacement_uses_original_descriptor(self):
        def swap():
            self.before.rename(self.home / "retired")
            self.before.write_bytes(self.after.read_bytes())
        self.paused(swap, 3, 1)

    def test_valid_in_place_change_on_either_input_is_rejected(self):
        for target, other, ordinal in ((self.before, self.after, 3), (self.after, self.before, 4)):
            original = target.read_bytes()
            self.paused(lambda: target.write_bytes(other.read_bytes()), ordinal, 2)
            target.write_bytes(original)

    def test_limit_one_byte_short_and_exact_size(self):
        for n, status in ((len(self.reference) - 1, 2), (len(self.reference), 1)):
            def limit():
                resource.setrlimit(resource.RLIMIT_FSIZE, (n, n))
            self.invoke(CLI, *DIFF, *BATCH, cap=limit, status=status)
        self.assertEqual(self.target.read_bytes(), self.reference)

    def test_prefix_labels_and_names_fit_descriptor_limit(self):
        left, right = {}, {}
        for root in ("a", "a-", "a.", "a0", "aa"):
            left[root], right[root] = {}, {}
            for i in range(64):
                suffix = b"z" * i
                data = model.file(bytes([i]))
                left[root][b"b\t\n\xff" + suffix] = data
                right[root][b"a" + suffix] = data
        self.before.write_bytes(snapshot(left))
        self.after.write_bytes(snapshot(right))
        expected = self.invoke(CLI, *DIFF)
        self.assertEqual(len(expected.splitlines()), 320)

        def cap():
            resource.setrlimit(resource.RLIMIT_NOFILE, (24, 24))
        self.invoke(CLI, *DIFF, "--chunk-entries=1", *BATCH[2:], cap=cap)
        self.assertEqual(self.target.read_bytes(), expected)
        self.assertEqual(list(self.saved.iterdir()), [self.target])

    def test_options_are_scoped_and_invalid_inputs_leave_no_output(self):
        for args in ((*DIFF[:3], *BATCH), (*DIFF, *BATCH[:2]), (*DIFF, *BATCH, "--chunk-entries=5"),
                     (*DIFF, "--chunk-entries=0", *BATCH[2:]),
                     (*DIFF, "--chunk-entries=1000001", *BATCH[2:])):
            self.invoke(CLI, *args, status=2)
        self.after.write_bytes(self.after.read_bytes()[:-1])
        self.invoke(CLI, *DIFF, *BATCH, status=2)


if __name__ == "__main__":
    unittest.main()

"""Descriptor identity, byte corruption and publication limits for streamed chains."""

import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest

import chain as w


REWIND = Path(sys.argv.pop(1)).resolve(strict=True)
CHAIN = ("base", "first", "last")
SAVE = ("replay", "--stream-steps", *CHAIN, "--output", "out/saved")
COMPACT = ("squash", *SAVE[1:])
HISTORY = ("history", "base", "--step", "first", "--step", "last")
AUDIT = (*HISTORY, "--stream-steps", "--output", "out/saved")
SUMMARY = (*HISTORY, "--stream-steps", "--summary")


class StreamFaults(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-stream-fault-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.target = self.out / "saved"
        a = w.inventory(129)
        b = w.update(a, w.RAW, puts={w.FRESH: w.file(b"new")})
        c = w.update(b, w.FRESH, puts={w.CHILD: w.file(b"replaced")})
        (self.home / "base").write_bytes(w.snapshot(a)[0])
        (self.home / "first").write_bytes(w.patch(a, b))
        (self.home / "last").write_bytes(w.patch(b, c))
        (self.home / "identity").write_bytes(w.patch(a, a))
        self.other_last = w.patch(b, b)
        self.expected = w.snapshot(c)[0]
        self.compact = w.patch(a, c)

    def refused(self, *args, index=None, limits=None):
        binary = REWIND if index else w.CLI
        p = subprocess.run([binary, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=15, preexec_fn=limits,
                           env=dict(os.environ, PATHQUILL_TEST_REWIND=str(index or 0)))
        self.assertEqual((p.returncode, p.stdout), (2, b""), p.stderr)
        self.assertTrue(p.stderr)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_every_original_descriptor_must_rewind(self):
        for index in range(1, 4):
            for args in (("verify", *CHAIN, "--stream-steps"), SAVE, AUDIT, SUMMARY):
                with self.subTest(index=index, args=args):
                    self.refused(*args, index=index)
        for index in range(1, 7):
            with self.subTest(index=index, args=COMPACT):
                self.refused(*COMPACT, index=index)

    def test_streaming_preserves_the_exact_output_size_boundary(self):
        def set_limit():
            size = len(self.expected) - 1
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
        self.refused(*SAVE, limits=set_limit)

    def test_compact_output_stops_one_byte_short(self):
        def set_limit():
            size = len(self.compact) - 1
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
        self.refused(*COMPACT, limits=set_limit)

    def history_reference(self):
        return subprocess.run([w.CLI, *HISTORY], cwd=self.home, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=15, check=True).stdout

    def test_audit_output_stops_one_byte_short(self):
        size = len(self.history_reference()) - 1
        self.assertGreater(size, 0)

        def set_limit():
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
        self.refused(*AUDIT, limits=set_limit)

    def test_limited_descriptors_fail_closed_with_ordinary_fallback_available(self):
        chain = ("base", *(["identity"] * 64))
        self.refused("verify", *chain, "--stream-steps", limits=w.limit_descriptors)
        self.refused("replay", *chain, "--stream-steps", "--output", self.target,
                     limits=w.limit_descriptors)
        self.refused("squash", *chain, "--stream-steps", "--output", self.target,
                     limits=w.limit_descriptors)
        self.refused("history", "base", *(["--step=identity"] * 64), "--stream-steps",
                     "--summary", limits=w.limit_descriptors)
        p = subprocess.run([w.CLI, "replay", *chain, "--output", self.target],
                           cwd=self.home, stdin=subprocess.DEVNULL, timeout=15,
                           capture_output=True, preexec_fn=w.limit_descriptors)
        self.assertEqual((p.returncode, p.stdout), (0, b""), p.stderr)
        self.assertEqual(self.target.read_bytes(), (self.home / "base").read_bytes())

    def on_rewind(self, update, result, *, args=SAVE):
        # Pause before the last delta's final pass. The child must either
        # keep its pinned file or reject a mutation, never switch endpoints.
        env = dict(os.environ, PATHQUILL_TEST_WAIT="6" if args == COMPACT else "3")
        expected = self.compact if args == COMPACT else self.expected
        if args == AUDIT and result == 0:
            expected = self.history_reference()
        with subprocess.Popen([REWIND, *args], cwd=self.home, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 10)[0])
                self.assertEqual(p.stderr.readline(), b"rewind pending\n")
                self.assertFalse(self.target.exists())
                update(self.home / "last")
                data, err = p.communicate(input=b"g", timeout=15)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)
        self.assertEqual((p.returncode, data), (result, b""), err)
        if result:
            self.assertTrue(err)
            self.assertEqual(list(self.out.iterdir()), [])
        else:
            self.assertEqual(self.target.read_bytes(), expected)
        return err

    def test_replacing_a_name_keeps_the_original_inode(self):
        def replace(path):
            path.rename(self.home / "retired")
            path.write_bytes(self.other_last)
        self.on_rewind(replace, 0)

    def test_replacing_a_valid_delta_in_place_cannot_redirect_replay(self):
        err = self.on_rewind(lambda path: path.write_bytes(self.other_last), 2)
        self.assertIn(b"changed between comparison passes", err)

    def corrupt(self, path):
        original = path.read_bytes()
        damaged = original.replace(b'"0640"', b'"0641"', 1)
        self.assertNotEqual(original, damaged)
        path.write_bytes(damaged)

    def test_silent_body_corruption_fails_in_second_pass(self):
        self.assertIn(b"checksum mismatch", self.on_rewind(self.corrupt, 2))

    def test_compaction_third_pass_uses_the_original_inode(self):
        def replace(path):
            path.rename(self.home / "retired")
            path.write_bytes(self.other_last)
        self.on_rewind(replace, 0, args=COMPACT)

    def test_compaction_rejects_third_pass_replacement_in_place(self):
        err = self.on_rewind(lambda path: path.write_bytes(self.other_last), 2, args=COMPACT)
        self.assertIn(b"changed between comparison passes", err)

    def test_audit_uses_original_deltas_after_rename(self):
        def replace(path):
            path.rename(self.home / "retired")
            path.write_bytes(self.other_last)
        self.on_rewind(replace, 0, args=AUDIT)

    def test_audit_rejects_a_changed_input_in_the_emission_pass(self):
        self.assertIn(b"checksum mismatch", self.on_rewind(self.corrupt, 2, args=AUDIT))

    def test_corruption_releases_no_summary_even_on_stdout(self):
        self.assertIn(b"checksum mismatch", self.on_rewind(self.corrupt, 2, args=SUMMARY))

    def test_compaction_rejects_third_pass_corruption(self):
        self.assertIn(b"checksum mismatch", self.on_rewind(self.corrupt, 2, args=COMPACT))


if __name__ == "__main__":
    unittest.main()

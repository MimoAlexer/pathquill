"""Late failures and descriptor identity for check --chunk-entries."""

import contextlib
import fcntl
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest


CLI, READ, REWIND = (Path(arg).resolve(strict=True) for arg in sys.argv[1:4])
del sys.argv[1:4]
ROOT = ("--root", "app=tree")
OUTPUTS = ("--checkpoint", "--delta-output")


class CheckedPublication(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-commit-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.tree = self.home / "tree"
        self.tree.mkdir()
        self.out = self.home / "out"
        self.out.mkdir()
        self.target = self.out / "result"
        self.base = self.home / "base"
        self.note = self.tree / "note"
        self.note.write_bytes(b"old")
        self.record()

    def record(self):
        self.base.write_bytes(self.ordinary("snapshot", *ROOT))
        self.note.write_bytes(b"current")
        self.now = self.ordinary("snapshot", *ROOT)
        (self.home / "now").write_bytes(self.now)
        self.report = self.ordinary("diff", "base", "now")
        self.delta = self.ordinary("delta", "base", "now")

    def ordinary(self, *args):
        p = subprocess.run([CLI, *args], cwd=self.home, capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def args(self, binary, output):
        return [binary, "check", "base", *ROOT, "--chunk-entries", "1024", output, self.target]

    def failures(self, binary, flag, env, *, limit=None):
        def cap():
            if limit is not None:
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

        p = subprocess.run(self.args(binary, flag), cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=15, preexec_fn=cap,
                           env=dict(os.environ, **env))
        self.assertEqual((p.returncode, p.stdout), (2, b""), p.stderr)
        self.assertTrue(p.stderr)
        self.assertEqual(list(self.out.iterdir()), [])
        return p.stderr

    def test_each_rewind_failure_prevents_publication(self):
        # One sorted run needs two rewinds. Reopen the live snapshot and
        # reread the base. Copying a checkpoint takes one further rewind,
        # saving a delta takes two. The staged report is read twice.
        for output, count in zip(OUTPUTS, (7, 8)):
            for index in range(1, count + 1):
                with self.subTest(output=output, index=index):
                    self.failures(REWIND, output, {"PATHQUILL_TEST_REWIND": str(index)})
            cmd = self.args(REWIND, output)
            cmd[-1] = self.home / output
            p = subprocess.run(cmd, cwd=self.home, capture_output=True, timeout=12,
                               stdin=subprocess.DEVNULL,
                               env=dict(os.environ, PATHQUILL_TEST_REWIND=str(count + 1)))
            self.assertEqual((p.returncode, p.stdout), (1, self.report), p.stderr)
            self.assertEqual(cmd[-1].read_bytes(), self.now if output == OUTPUTS[0] else self.delta)

    def test_silent_changes_in_temporary_snapshot_or_report(self):
        for output in OUTPUTS:
            for kind, read in (("snapshot", 1), ("snapshot", 2), ("report", 1)):
                with self.subTest(output=output, kind=kind, read=read):
                    err = self.failures(READ, output, {"PATHQUILL_TEST_TEMP_KIND": kind,
                                                       "PATHQUILL_TEST_CHUNK_READ": str(read)})
                    self.assertIn(b"checksum" if kind == "snapshot" else b"report changed", err)

    @contextlib.contextmanager
    def child(self, command, **env):
        # Set the pipe size before exec, even if a very fast child would
        # otherwise have filled the original pipe before its parent runs.
        def small_pipe():
            fcntl.fcntl(1, getattr(fcntl, "F_SETPIPE_SZ", 1031), 4096)

        with subprocess.Popen(command, cwd=self.home, bufsize=0, stdin=subprocess.PIPE,
                              preexec_fn=small_pipe,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=dict(os.environ, **env)) as p:
            try:
                yield p
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)

    def test_renaming_the_base_does_not_switch_to_a_new_file(self):
        with self.child(self.args(REWIND, "--delta-output"), PATHQUILL_TEST_WAIT="4") as p:
            self.assertTrue(select.select([p.stderr], [], [], 10)[0])
            self.assertEqual(p.stderr.readline(), b"rewind pending\n")
            self.base.rename(self.home / "original")
            self.base.write_bytes(self.now)
            data, err = p.communicate(input=b"g", timeout=10)
        self.assertEqual((p.returncode, data), (1, self.report), err)
        self.assertEqual(self.target.read_bytes(), self.delta)

    def test_changed_contents_on_the_original_descriptor_are_rejected(self):
        # Replacing bytes in place with a different *valid* snapshot must
        # fail even though its checksum, hierarchy and labels all match it.
        for ordinal in (4, 5):
            with self.subTest(ordinal=ordinal):
                original = self.base.read_bytes()
                with self.child(self.args(REWIND, "--delta-output"),
                                PATHQUILL_TEST_WAIT=str(ordinal)) as p:
                    self.assertTrue(select.select([p.stderr], [], [], 10)[0])
                    self.assertEqual(p.stderr.readline(), b"rewind pending\n")
                    self.base.write_bytes(self.now)
                    data, err = p.communicate(input=b"g", timeout=10)
                self.assertEqual((p.returncode, data), (2, b""), err)
                self.assertIn(b"changed between comparison passes", err)
                self.assertEqual(list(self.out.iterdir()), [])
                self.base.write_bytes(original)

    def many(self):
        for i in range(256):
            os.link(self.note, self.tree / f"item-{i:03}")
        self.note.write_bytes(b"earlier")
        self.record()
        self.assertGreater(len(self.report), max(65536, len(self.now), len(self.delta)))

    def test_report_short_write_does_not_publish(self):
        self.many()
        for output in OUTPUTS:
            self.failures(CLI, output, {}, limit=len(self.report) - 1)

    @contextlib.contextmanager
    def stalled(self, flag):
        self.many()
        with self.child(self.args(CLI, flag)) as p:
            self.assertTrue(select.select([p.stdout], [], [], 10)[0])
            first = p.stdout.read(1)
            self.assertEqual(first, self.report[:1])
            self.assertIsNone(p.poll())
            self.assertFalse(self.target.exists())
            yield p

    def test_closed_consumer_cancels_saved_result(self):
        with self.stalled("--delta-output") as p:
            p.stdout.close()
            self.assertEqual(p.wait(timeout=10), 2)
            self.assertTrue(p.stderr.read())
        self.assertEqual(list(self.out.iterdir()), [])

    def test_collision_after_first_report_byte_preserves_winner(self):
        with self.stalled("--checkpoint") as p:
            with self.target.open("xb") as winner:
                winner.write(b"already saved")
            data, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, data), (2, self.report[1:]), err)
        self.assertEqual(list(self.out.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b"already saved")

    def test_destination_directory_swap_cancels_commit(self):
        with self.stalled("--checkpoint") as p:
            retired = self.home / "retired"
            self.out.rename(retired)
            self.out.mkdir()
            data, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, data), (2, self.report[1:]), err)
        self.assertIn(b"output directory changed", err)
        self.assertEqual(list(self.out.iterdir()) + list(retired.iterdir()), [])

    def test_root_swap_cancels_commit(self):
        with self.stalled("--delta-output") as p:
            self.tree.rename(self.home / "retired")
            self.tree.mkdir()
            data, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, data), (2, self.report[1:]), err)
        self.assertIn(b"changed during output", err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_later_edits_do_not_change_the_staged_observation(self):
        with self.stalled("--checkpoint") as p:
            self.note.write_bytes(b"later")
            data, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, data), (1, self.report[1:]), err)
        self.assertEqual(self.target.read_bytes(), self.now)
        self.assertNotEqual(self.ordinary("snapshot", *ROOT), self.now)


if __name__ == "__main__":
    unittest.main()

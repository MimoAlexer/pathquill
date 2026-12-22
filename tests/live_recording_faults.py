"""Check placement, input identity, parser boundaries and detachment after startup."""

import fcntl
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import unittest

import watch_report as w
from watch_summary import delta


REWIND = Path(sys.argv.pop(1)).resolve(strict=True)
RECORDING = ("--recording", "archive")
CHECK = ("check", *RECORDING, *w.BIND)
WATCH = ("watch", *RECORDING, *w.BIND, "--scans", "1", "--debounce-ms", "0")
BATCH = ("--stream-steps", "--chunk-entries", "4")


def filename(number):
    return f"step-{number:020d}.delta"


class LiveFaults(unittest.TestCase):
    def setUp(self):
        w.WatchReports.setUp(self)
        self.out = self.base / "output"
        self.out.mkdir()
        self.folder = self.base / "archive"
        self.folder.mkdir()
        self.members = {"base.pq": w.snapshot(w.LIVE), filename(38): delta(w.LIVE, w.OLD),
                        filename(472): delta(w.OLD, w.OLD)}
        for name, data in self.members.items():
            (self.folder / name).write_bytes(data)
        # These plausible, valid input files would make a mistaken open
        # relative to the process working directory appear to succeed.
        (self.base / "base.pq").write_bytes(w.snapshot(w.LIVE))
        for n in (38, 472):
            (self.base / filename(n)).write_bytes(delta(w.LIVE, w.LIVE))

    def reject(self, *args):
        p = subprocess.run([w.CLI, *args, "--stats"], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""), (args, p.stderr))
        self.assertTrue(p.stderr)
        self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, self.members)

    def test_incompatible_inputs_and_flags(self):
        for prefix in (WATCH, CHECK):
            for args in (("--from", "base.pq"), ("--step", filename(38)), ("base.pq",),
                         ("--recording", "archive"), ("--recording=",), ("--stream-steps",)):
                with self.subTest(prefix=prefix[0], extra=args):
                    self.reject(*prefix, *args)
        for args in (("--include", "**"), ("--exclude", "ignored"),
                     ("--filters-from", "capture.json")):
            self.reject(*WATCH, *args)
        self.reject("check", *RECORDING, "--root", "unexpected=live/alpha")
        self.reject("watch", *RECORDING, "--scans", "1", "--root", "alpha=live/alpha")

    def test_outputs_cannot_be_members_even_through_an_alias(self):
        for prefix in (WATCH, CHECK, (*CHECK, *BATCH)):
            for flag in ("--delta-output", "--checkpoint"):
                self.reject(*prefix, flag, "archive/../archive/output")
                self.reject(*prefix, flag, "archive/" + filename(39))
        self.reject(*WATCH, "--record-steps", "archive/../archive")

    def test_profile_and_saved_results_use_the_recording_directory(self):
        expected = delta(w.OLD, w.LIVE)
        for i, prefix in enumerate((CHECK, (*CHECK, *BATCH), WATCH)):
            target = self.out / f"result-{i}"
            extra = () if prefix == WATCH else ("--filters-from", "capture.json")
            p = subprocess.run([w.CLI, *prefix, *extra, "--delta-output", target], cwd=self.base,
                               capture_output=True, stdin=subprocess.DEVNULL, timeout=12)
            self.assertEqual(p.returncode, 0 if prefix == WATCH else 1, p.stderr)
            self.assertIn(b'"event":"replaced"', p.stdout)
            self.assertEqual(target.read_bytes(), expected)

    def finish(self, child):
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)

    def test_batch_rejects_identical_member_replacement_before_first_poll(self):
        args = [REWIND, *CHECK, *BATCH, "--stats", "--checkpoint", "output/new"]
        with subprocess.Popen(args, cwd=self.base, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=dict(os.environ, PATHQUILL_TEST_WAIT="1")) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 12)[0])
                self.assertEqual(p.stderr.readline(), b"rewind pending\n")
                item = self.folder / filename(38)
                item.rename(self.base / "retired")
                item.write_bytes(self.members[filename(38)])
                data, err = p.communicate(input=b"g", timeout=12)
            finally:
                self.finish(p)
        self.assertEqual((p.returncode, data), (2, b""), err)
        self.assertNotIn(b"pathquill.scan.v1", err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_input_session_can_go_offline_once_watch_is_ready(self):
        args = [w.CLI, "watch", *RECORDING, *w.BIND, "--stats", "--scans", "2",
                "--interval-ms", "450", "--debounce-ms", "0", "--only", "never",
                "--delta-output", "output/next"]
        with subprocess.Popen(args, cwd=self.base, stdin=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as p:
            try:
                self.assertTrue(select.select([p.stderr], [], [], 10)[0])
                self.assertEqual(json.loads(p.stderr.readline())["scan"], 1)
                self.folder.rename(self.base / "offline")
                self.folder.mkdir()
                (self.folder / "base.pq").write_bytes(b"never opened")
                data, err = p.communicate(timeout=10)
            finally:
                self.finish(p)
        self.assertEqual((p.returncode, data), (0, b""), err)
        self.assertEqual(json.loads(err)["scan"], 2)
        self.assertEqual((self.out / "next").read_bytes(), delta(w.OLD, w.LIVE))

    def blocked_report(self, *flags):
        source = self.live / "alpha/src/changed.txt"
        for n in range(500):
            os.link(source, self.live / "alpha" / f"report-{n}.txt")

        def small_pipe():
            fcntl.fcntl(1, getattr(fcntl, "F_SETPIPE_SZ", 1031), 4096)

        command = [w.CLI, *CHECK, *flags, "--checkpoint", "output/pending"]
        with subprocess.Popen(command, cwd=self.base, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              bufsize=0, preexec_fn=small_pipe) as p:
            try:
                self.assertTrue(select.select([p.stdout], [], [], 15)[0])
                self.assertIn(b"pathquill.change.v1", p.stdout.readline())
                self.assertFalse((self.out / "pending").exists())
                (self.folder / "later").write_bytes(b"recording changed")
                _, err = p.communicate(timeout=15)
            finally:
                self.finish(p)
        self.assertEqual(p.returncode, 2, err)
        self.assertTrue(err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_regular_check_revalidates_source_after_a_blocked_report(self):
        self.blocked_report()

    def test_batched_check_revalidates_source_after_a_blocked_report(self):
        self.blocked_report(*BATCH)


if __name__ == "__main__":
    unittest.main()

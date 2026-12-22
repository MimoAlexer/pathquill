"""Exercise a recording under write, redirection and directory failures."""

import fcntl
import json
import os
import resource
import select
import signal
import subprocess
import tempfile
import unittest

import watch_report as w
from watch_record import filename
from watch_summary import delta


class RecordingFaults(unittest.TestCase):
    setUp = w.WatchReports.setUp
    watch = w.WatchReports.watch

    def command(self, *extra, directory="log", scans=1):
        return [w.CLI, "watch", *w.BIND, *w.RESUME, "--record-steps", directory,
                "--debounce-ms", "0", "--scans", str(scans), *extra]

    def refuse(self, command, **kwargs):
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
        done = subprocess.run(command, stdin=subprocess.DEVNULL, cwd=self.base,
                              timeout=15, **kwargs)
        self.assertEqual(done.returncode, 2, (command, done.stdout, done.stderr))
        if done.stdout is not None:
            self.assertEqual(done.stdout, b"")
        if done.stderr is not None:
            self.assertTrue(done.stderr)

    def contents(self, folder, **extra):
        expected = {"base.pq": w.snapshot(w.OLD), **extra}
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, expected)

    def test_external_empty_directory_required(self):
        log = self.base / "log"
        log.mkdir()
        (self.base / "alias").symlink_to("log")
        (self.base / "hidden").mkdir()
        (self.base / "hidden/.keep").write_bytes(b"private")
        (self.base / "busy").mkdir()
        (self.base / "busy/.keep").write_bytes(b"preserve this")
        (self.base / "busy/base.pq").symlink_to("missing")
        pruned = self.live / "zulu/pruned/nested"
        pruned.mkdir(parents=True, exist_ok=True)
        (self.base / "empty-parent").mkdir()
        (self.base / "outer-link").symlink_to("empty-parent")
        (self.base / "empty-parent/leaf").mkdir()
        for path in ("", "busy", "hidden", "absent", "base", "alias", "outer-link/leaf",
                     "live/alpha", pruned, "live/zulu/pruned/nested/../nested"):
            with self.subTest(path=path):
                self.refuse(self.command(directory=path))
        self.assertEqual(list(log.iterdir()), [])
        self.assertEqual(list(pruned.iterdir()), [])
        self.assertEqual(list((self.base / "empty-parent/leaf").iterdir()), [])
        self.assertEqual((self.base / "hidden/.keep").read_bytes(), b"private")
        self.assertEqual((self.base / "busy/.keep").read_bytes(), b"preserve this")
        self.assertEqual(os.readlink(self.base / "busy/base.pq"), "missing")

    def test_single_destination_only(self):
        (self.base / "log").mkdir()
        for flag in ("--checkpoint", "--delta-output", "--record-steps"):
            self.refuse(self.command(flag, "unexpected"))
        self.refuse([w.CLI, "snapshot", *w.BIND, "--record-steps", "log"])
        self.refuse([w.CLI, "check", "base", *w.BIND, "--record-steps", "log"])
        self.assertFalse((self.base / "unexpected").exists())
        self.assertEqual(list((self.base / "log").iterdir()), [])

    def test_broken_readiness_keeps_directory_empty(self):
        log = self.base / "log"
        log.mkdir()
        read, write = os.pipe()
        os.close(read)
        with os.fdopen(write, "wb") as err:
            self.refuse(self.command(), stderr=err)
        self.assertEqual(list(log.iterdir()), [])

    def test_broken_report_keeps_only_the_completed_base(self):
        log = self.base / "log"
        log.mkdir()
        read, write = os.pipe()
        os.close(read)
        with os.fdopen(write, "wb") as out:
            self.refuse(self.command(), stdout=out)
        self.contents(log)

    def test_short_baseline_and_short_delta(self):
        base_bytes = len(w.snapshot(w.OLD))
        step_bytes = len(delta(w.OLD, w.LIVE))
        self.assertGreater(step_bytes, base_bytes)
        for name, length in (("base-short", base_bytes), ("step-short", step_bytes)):
            log = self.base / name
            log.mkdir()

            def short():
                resource.setrlimit(resource.RLIMIT_FSIZE, (length - 1, length - 1))
            self.refuse(self.command(directory=name), preexec_fn=short)
            if name == "base-short":
                self.assertEqual(list(log.iterdir()), [])
            else:
                self.contents(log)

    def blocked(self, action, code=2):
        log = self.base / "log"
        log.mkdir()
        # The unconsumed report exceeds the pipe. The private delta is
        # complete but its name cannot be published until stdout flushes.
        source = self.live / "alpha/src/changed.txt"
        for i in range(1600):
            os.link(source, self.live / "alpha" / f"extra-{i}.txt")
        def small_pipe():
            fcntl.fcntl(1, getattr(fcntl, "F_SETPIPE_SZ", 1031), 4096)

        with subprocess.Popen(self.command(), cwd=self.base, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              preexec_fn=small_pipe, bufsize=0) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 15)[0])
                row = proc.stdout.readline()
                self.assertEqual(json.loads(row)["scan"], 1)
                self.assertFalse((log / filename(1)).exists())
                self.assertEqual((log / "base.pq").read_bytes(), w.snapshot(w.OLD))
                action(log, proc)
                _, err = proc.communicate(timeout=15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        self.assertIn(proc.returncode, (code,) if isinstance(code, int) else code, err)

    def test_directory_swap_during_blocked_report(self):
        original = self.base / "original"

        def move(log, _):
            log.rename(original)
            log.mkdir()
        self.blocked(move)
        self.contents(original)
        self.assertEqual(list((self.base / "log").iterdir()), [])

    def test_concurrent_creator_keeps_its_file(self):
        def create(log, _):
            (log / filename(1)).write_bytes(b"already here")
        self.blocked(create)
        self.contents(self.base / "log", **{filename(1): b"already here"})

    def test_interrupt_while_report_is_blocked(self):
        # Depending on the stream implementation, the interrupted write
        # itself may fail or the signal may be observed at commit time.
        self.blocked(lambda _, p: p.send_signal(signal.SIGINT), (2, 130))
        self.contents(self.base / "log")

    def test_moving_the_recording_inside_a_root_stops_before_the_next_scan(self):
        log = self.base / "log"
        log.mkdir()
        moved = self.live / "alpha/recorded"
        command = self.command("--stats", "--interval-ms", "450", "--summary", scans=3)
        with subprocess.Popen(command, cwd=self.base, stdin=subprocess.DEVNULL, bufsize=0,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                for scan in (1, 2):
                    self.assertTrue(select.select([proc.stderr], [], [], 10)[0])
                    self.assertEqual(json.loads(proc.stderr.readline())["scan"], scan)
                log.rename(moved)
                log.mkdir()
                _, err = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        self.assertEqual(proc.returncode, 2, err)
        self.assertNotIn(b'"scan":3', err)
        self.contents(moved, **{filename(1): delta(w.OLD, w.LIVE)})
        self.assertEqual(list(log.iterdir()), [])

    def test_last_pending_edit_cancels_without_a_new_settlement(self):
        log = self.base / "log"
        log.mkdir()
        path = self.live / "zulu/late.txt"
        w.write(self.base / "late", w.file(b"temporary"))
        actions = (lambda: (self.base / "late").rename(path),
                   lambda: path.rename(self.base / "late"))
        n = len(w.LIVE)
        self.watch(*w.RESUME, "--record-steps", log, "--only", "nothing",
                   "--max-delay-ms", "1", quiet=w.DAY, cap=3, polls=3,
                   after=actions, counts=(n, n + 1, n))
        self.contents(log, **{filename(3): delta(w.OLD, w.LIVE)})


if __name__ == "__main__":
    unittest.main()

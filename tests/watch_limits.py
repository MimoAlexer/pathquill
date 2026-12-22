"""Black-box watch deadlines. Run with python3 tests/watch_limits.py ./pathquill."""

import hashlib
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
DAY = "86400000"
QUIET = ("--debounce-ms", DAY)
LIMITS = ("--max-delay-ms", "1", "--idle-ms", "1")


def digest(data):
    return hashlib.sha256(data).hexdigest()


class WatchLimits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-watch-limits-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.tree = self.base / "tree"
        self.tree.mkdir()
        self.note = self.tree / "note"
        self.note.write_bytes(b"old")
        self.roots = ("--root", "A=tree")
        self.initial = self.cli("snapshot", *self.roots).stdout
        (self.base / "before").write_bytes(self.initial)

    def cli(self, *args, status=0):
        p = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=8)
        self.assertEqual(p.returncode, status, (args, p.stderr))
        if status:
            self.assertEqual(p.stdout, b"")
            self.assertTrue(p.stderr)
            self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        return p

    def watch(self, *args, polls, after=(), status=0):
        # Deadlines are either far shorter than a poll or a full day.
        # Synchronize live edits on flushed metrics, never wall-clock sleeps.
        interval = "150" if after else "25"
        command = [CLI, "watch", *self.roots, "--stats", "--interval-ms", interval, *args]
        p = subprocess.Popen(command, cwd=self.base, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        lines = []
        try:
            for scan, action in enumerate(after, 1):
                self.assertTrue(select.select([p.stderr], [], [], 5)[0], "missing scan metrics")
                line = p.stderr.readline()
                self.assertTrue(line, f"watch stopped before scan {scan}")
                self.assertEqual(json.loads(line)["scan"], scan)
                lines.append(line)
                action()
            stdout, tail = p.communicate(timeout=8)
            self.assertEqual(p.returncode, status, (args, lines, tail))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
            p.stderr.close()

        lines.extend(tail.splitlines(keepends=True))
        if status:
            self.assertTrue(lines[polls:], "expected a checkpoint diagnostic")
            self.assertNotIn(b"pathquill.scan.v1", b"".join(lines[polls:]))
        else:
            self.assertEqual(len(lines), polls, lines)
        self.assertEqual(len(lines[:polls]), polls)
        for scan, line in enumerate(lines[:polls], 1):
            self.assertTrue(line.endswith(b"\n"), line)
            row = json.loads(line)
            self.assertEqual((row["schema"], row["scan"]), ("pathquill.scan.v1", scan))
        self.assertEqual((self.base / "before").read_bytes(), self.initial)
        if stdout:
            self.assertTrue(stdout.endswith(b"\n"))
        return [json.loads(line) for line in stdout.splitlines()]

    def checkpoint(self, name):
        expected = self.cli("snapshot", *self.roots).stdout
        self.assertEqual((self.base / name).read_bytes(), expected)

    def test_idle_starts_at_silent_baseline(self):
        # With no scan bound the idle deadline must end the watch by itself.
        self.assertEqual(self.watch("--idle-ms=1", "--checkpoint", "fresh", polls=2), [])
        self.checkpoint("fresh")
        self.assertEqual(self.watch("--from", "before", "--idle-ms", "1",
                                    "--scans", "8", polls=2), [])
        self.assertEqual(self.watch("--idle-ms", DAY, "--max-delay-ms", DAY,
                                    "--scans", "1", polls=1), [])

    def test_forced_latest_value_and_independent_path_deadlines(self):
        self.note.write_bytes(b"intermediate")

        def edit():
            self.note.write_bytes(b"latest")
            (self.tree / "second").write_bytes(b"late")

        events = self.watch("--from", "before", *QUIET, *LIMITS, "--scans", "8",
                            "--checkpoint", "forced", polls=4, after=(edit,))
        # The second path first differs on poll 2, so it cannot inherit the
        # older path's deadline. Poll 3 publishes and poll 4 is idle.
        self.assertEqual([(r["scan"], r["event"], r["path"]) for r in events],
                         [(2, "modified", "note"), (3, "added", "second")])
        self.assertEqual(events[0]["before"]["sha256"], digest(b"old"))
        self.assertEqual(events[0]["after"]["sha256"], digest(b"latest"))
        self.assertEqual(events[1]["after"]["sha256"], digest(b"late"))
        self.checkpoint("forced")

    def test_cancellation_restarts_idle_without_a_phantom_event(self):
        self.note.write_bytes(b"temporary")
        events = self.watch("--from", "before", *QUIET, *LIMITS, "--scans", "7",
                            "--checkpoint", "restored", polls=3,
                            after=(lambda: self.note.write_bytes(b"old"),))
        self.assertEqual(events, [])
        self.assertEqual((self.base / "restored").read_bytes(), self.initial)

    def test_canceled_burst_cannot_advance_the_next_deadline(self):
        self.note.write_bytes(b"canceled")
        events = self.watch("--from", "before", *QUIET, *LIMITS, "--scans", "8",
                            "--checkpoint", "next", polls=5, after=(
                                lambda: self.note.write_bytes(b"old"),
                                lambda: self.note.write_bytes(b"new"),
                            ))
        event, = events
        self.assertEqual((event["scan"], event["event"], event["path"]), (4, "modified", "note"))
        self.assertEqual(event["before"]["sha256"], digest(b"old"))
        self.assertEqual(event["after"]["sha256"], digest(b"new"))
        self.checkpoint("next")

    def test_pending_work_blocks_idle_but_never_overrides_scan_cap(self):
        self.note.write_bytes(b"unsettled")
        args = ("--from", "before", *QUIET, "--max-delay-ms", DAY,
                "--idle-ms", "1", "--scans", "4")
        self.assertEqual(self.watch(*args, polls=4), [])
        names = set(self.base.iterdir())
        self.assertEqual(self.watch(*args, "--checkpoint", "refused", polls=4, status=2), [])
        self.assertEqual(set(self.base.iterdir()), names)
        self.assertFalse((self.base / "refused").exists())

    def test_normal_debounce_and_final_poll_still_publish(self):
        self.note.write_bytes(b"changed")
        for quiet, cap, scan in (("0", DAY, 1), ("1", DAY, 2), (DAY, "1", 2)):
            with self.subTest(quiet=quiet, max_delay=cap):
                name = "settled-" + quiet
                events = self.watch("--from", "before", "--debounce-ms", quiet,
                                    "--max-delay-ms", cap, "--idle-ms", DAY,
                                    "--scans", str(scan), "--checkpoint", name, polls=scan)
                event, = events
                self.assertEqual((event["event"], event["scan"]), ("modified", scan))
                self.checkpoint(name)

    def test_bounds_duplicates_and_command_scope(self):
        self.cli("delta", "before", "before", "--output", "delta")
        other = [
            ("snapshot", *self.roots), ("check", "before", *self.roots),
            ("verify", "before"), ("inspect", "before"), ("diff", "before", "before"),
            ("history", "before", "before"), ("delta", "before", "before"),
            ("replay", "before", "delta"),
        ]
        watch = ("watch", *self.roots, "--stats", "--scans", "1")
        for flag in ("--max-delay-ms", "--idle-ms"):
            invalid = [(*watch, flag, x) for x in ("0", "-1", "1.5", "86400001", "no", "")]
            invalid.extend([(*watch, flag), (*watch, flag, "1", flag + "=2")])
            invalid.extend((*command, flag, "1") for command in other)
            for args in invalid:
                with self.subTest(args=args):
                    self.cli(*args, status=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main(verbosity=2)

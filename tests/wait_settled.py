"""Run python3 -B tests/wait_settled.py ./pathquill -v. Generated watch roots only."""

import select
import subprocess
import unittest

import debounce_stats as ds
import watch_bounds as wb
from watch_record import filename
from watch_summary import VIEW, delta, summary


w, metric = ds.w, ds.metric
WAIT = "--wait-settled"
ADDS = (*VIEW, "--label", "alpha", "--event", "added", "--check")
FORCE = ("--max-delay-ms", "1")
LATE = ("zulu", b"late.txt")


class WaitSettled(unittest.TestCase):
    setUp = ds.DebounceStats.setUp
    watch = ds.DebounceStats.watch
    stage = ds.DebounceStats.stage
    private = wb.WatchBounds.private
    batch = wb.WatchBounds.stage
    hard_stop = w.WatchReports.watch

    def test_resume_stops_at_first_settled_observation(self):
        (self.base / "current").write_bytes(w.snapshot(w.LIVE))
        self.watch("--from", "current", WAIT, "--check", metrics=[metric(1)], quiet=w.DAY, cap=5)
        self.watch(*w.RESUME, WAIT, *ADDS, "--checkpoint", "complete", status=1, cap=5,
                   metrics=[metric(1, started=8, settled=8, selected=2)],
                   expected=w.batch(1, [w.ADD, w.RAW]))
        self.private(self.base / "complete", w.snapshot(w.LIVE))
        self.watch(*w.RESUME, WAIT, "--event", "replaced", cap=4,
                   metrics=[metric(1, started=8, settled=8, selected=1)], expected=w.batch(1, [w.TYPE]))

    def test_recording_prefix_replay_and_hidden_delta(self):
        source = self.base / "source"
        source.mkdir()
        files = {"base.pq": w.snapshot(w.LIVE), filename(3): delta(w.LIVE, w.OLD),
                 filename(17): delta(w.OLD, w.LIVE)}
        for name in reversed(files):
            (source / name).write_bytes(files[name])
        self.watch("--recording", source, WAIT, "--check", metrics=[metric(1)], cap=5)
        self.watch("--recording", source, "--through-scan", "9", WAIT, "--label", "empty",
                   "--check", *FORCE, "--delta-output", "hidden.delta", quiet=w.DAY, stats=True,
                   metrics=[metric(1, started=8, pending=8), metric(2, settled=8, forced=8)], cap=5)
        self.private(self.base / "hidden.delta", files[filename(17)])
        self.assertEqual({p.name: p.read_bytes() for p in source.iterdir()}, files)

    def test_threshold_is_required_even_when_settled(self):
        self.watch(*w.FRESH, WAIT, "--until-change", cap=2, metrics=[metric(1), metric(2)])
        self.watch(*w.RESUME, WAIT, "--until-change", "--check", "--label", "empty", cap=3,
                   metrics=[metric(1, started=8, settled=8), metric(2), metric(3)])
        # A separate idle bound can finish before the third selected event.
        self.watch(*w.RESUME, WAIT, *ADDS, "--max-events", "3", "--idle-ms", "1", status=1,
                   metrics=[metric(1, started=8, settled=8, selected=2), metric(2)], cap=5,
                   expected=w.batch(1, [w.ADD, w.RAW]))

    def test_fresh_summary_threshold_accumulates_then_waits_for_hidden_change(self):
        pair, add_two = self.batch("pair", "src/batch", (b"one.txt", b"\xff.txt"))
        single, add_one = self.batch("single", "src/later", (b"two.txt",))
        first = {**w.LIVE, **pair}
        second = {**first, **single}
        final = {**second, LATE: w.file(b"not in this report")}
        hide = self.stage("hidden", LATE, final[LATE])
        rows = (summary(3, "alpha", w.LIVE, first, view=True, added=2)
                + summary(5, "alpha", first, second, view=True, added=1))
        # Poll 3 is settled below the threshold. Poll 5 meets it but the
        # unreported zulu addition is pending. Poll 6 is quiet in the view.
        self.watch(*w.FRESH, WAIT, *ADDS, *FORCE, "--max-events=3", "--summary",
                   "--checkpoint", "all.pq", quiet=w.DAY, status=1, expected=rows, cap=8,
                   after=(add_two, lambda: None, add_one, hide),
                   metrics=[metric(1), metric(2, started=2, pending=2),
                            metric(3, settled=2, forced=2, selected=2),
                            metric(4, started=1, pending=1),
                            metric(5, started=1, pending=1, settled=1, forced=1, selected=1),
                            metric(6, settled=1, forced=1)])
        self.private(self.base / "all.pq", w.snapshot(final))

    def test_live_reports_continue_while_draining_then_publish_one_recorded_step(self):
        visible = ("alpha", b"src/another.txt")
        hidden = ("alpha", b"src/hidden/last.txt")
        final = {**w.LIVE, LATE: w.file(b"hidden label"), visible: w.file(b"another"),
                 hidden: w.file(b"hidden by glob")}
        add_late = self.stage("one", LATE, final[LATE])
        add_visible = self.stage("two", visible, final[visible])
        add_hidden = self.stage("three", hidden, final[hidden])
        folder = self.base / "continuation"
        folder.mkdir()
        cmd = [w.CLI, "watch", *w.BIND, *w.RESUME, *ADDS, WAIT, "--until-change", *FORCE,
               "--debounce-stats", "--debounce-ms", w.DAY, "--interval-ms", "350",
               "--scans", "7", "--record-steps", folder]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=self.base, bufsize=0)

        def receive(stream, data):
            for expected in data.splitlines(keepends=True):
                self.assertTrue(select.select([stream], [], [], 5)[0], "report did not flush")
                self.assertEqual(stream.readline(), expected)

        try:
            receive(proc.stderr, metric(1, started=8, pending=8))
            add_late()
            receive(proc.stderr, metric(2, started=1, pending=1, settled=8, forced=8, selected=2))
            # The next addition depends on prompt delivery of the first batch.
            receive(proc.stdout, w.batch(2, [w.ADD, w.RAW]))
            add_visible()
            receive(proc.stderr, metric(3, started=1, pending=1, settled=1, forced=1))
            add_hidden()
            receive(proc.stderr, metric(4, started=1, pending=1, settled=1, forced=1, selected=1))
            receive(proc.stdout, w.batch(4, [visible], w.LIVE, final))
            stdout, stderr = proc.communicate(timeout=6)
            self.assertEqual((proc.returncode, stdout, stderr), (1, b"", metric(5, settled=1, forced=1)))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual({p.name for p in folder.iterdir()}, {"base.pq", filename(5)})
        self.private(folder / "base.pq", w.snapshot(w.OLD))
        self.private(folder / filename(5), delta(w.OLD, final))

    def test_cancellation_also_completes_a_latched_threshold(self):
        hide = self.stage("transient", LATE, w.file(b"temporary"))

        def cancel():
            (self.live / "zulu/late.txt").rename(self.base / "withdrawn")

        self.watch(*w.RESUME, WAIT, *ADDS, *FORCE, "--until-change", "--delta-output", "net",
                   quiet=w.DAY, status=1, cap=6, after=(hide, cancel), expected=w.batch(2, [w.ADD, w.RAW]),
                   metrics=[metric(1, started=8, pending=8),
                            metric(2, started=1, pending=1, settled=8, forced=8, selected=2),
                            metric(3, canceled=1)])
        self.private(self.base / "net", delta(w.OLD, w.LIVE))

    def test_independent_stops_with_pending_changes_block_saves(self):
        self.hard_stop(*w.RESUME, WAIT, "--duration-ms", "1", "--checkpoint", "unsafe.pq",
                       quiet=w.DAY, polls=1, cap=4, status=2)
        hide = self.stage("late", LATE, w.file(b"unfinished"))
        self.hard_stop(*w.RESUME, WAIT, *ADDS, *FORCE, "--max-events", "1",
                       "--delta-output", "unsafe.delta", quiet=w.DAY, polls=2, cap=2, status=2,
                       after=(hide,), counts=(len(w.LIVE), len(w.LIVE) + 1),
                       expected=w.batch(2, [w.ADD, w.RAW]))
        for name in ("unsafe.pq", "unsafe.delta"):
            self.assertFalse((self.base / name).exists())

    def test_requires_a_resume_or_selected_threshold(self):
        for flags in ((), ("--idle-ms", "1"), (*w.RESUME, WAIT), ("--until-change", "--max-events", "1")):
            proc = subprocess.run([w.CLI, "watch", *w.BIND, WAIT, *flags, "--scans", "1", "--stats"],
                                  cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""), flags)
            self.assertTrue(proc.stderr)
            self.assertNotIn(b"pathquill.scan.v1", proc.stderr)


if __name__ == "__main__":
    unittest.main()

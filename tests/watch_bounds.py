"""Run python3 -B tests/watch_bounds.py ./pathquill -v. Generated roots only."""

import json
import os
import subprocess
import time
import unittest

import watch_report as w
import watch_record as recording
from watch_summary import VIEW, summary


MAX = str((1 << 64) - 1)


class WatchBounds(unittest.TestCase):
    setUp = w.WatchReports.setUp
    watch = w.WatchReports.watch
    checkpoint = w.WatchReports.checkpoint
    private = recording.WatchRecord.private
    record = recording.WatchRecord.record

    def test_duration_caps_sleep_without_a_final_poll(self):
        # An entire day separates nominal polls. The outer timeout catches an
        # uncapped sleep, and a broad lower bound catches immediate shutdown.
        for name, source, duration, expected in (
            ("quiet", w.FRESH, "240", b""),
            ("resume", w.RESUME, "1", w.batch(1, [w.ADD, w.RAW])),
        ):
            with self.subTest(name=name):
                cmd = [w.CLI, "watch", *w.BIND, *source, "--stats", "--check",
                       "--interval-ms", w.DAY, "--duration-ms", duration, "--debounce-ms", "0",
                       "--event", "added", "--checkpoint", name]
                start = time.monotonic()
                proc = subprocess.run(cmd, cwd=self.base, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=8)
                elapsed = time.monotonic() - start
                self.assertEqual(proc.returncode, int(bool(expected)), proc.stderr)
                if name == "quiet":
                    self.assertGreaterEqual(elapsed, 0.15)
                self.assertEqual(proc.stdout, expected)
                metric = json.loads(proc.stderr)  # Exactly one metric, no extra poll.
                self.assertEqual((metric["schema"], metric["scan"], metric["entries"]),
                                 ("pathquill.scan.v1", 1, len(w.LIVE)))
                self.checkpoint(name)

    def test_first_matching_root_does_not_truncate_the_resumed_poll(self):
        # Alpha reaches the limit before zulu. Both must be in the same report.
        flags = (*w.RESUME, *VIEW, "--event", "added", "--event", "modified",
                 "--ignore-mode", "--max-events", "3", "--duration-ms", w.DAY)
        events = w.batch(1, [w.ADD, w.RAW, w.CHANGED, w.OTHER])
        self.watch(*flags, "--check", "--checkpoint", "complete", polls=1, expected=events, status=1)
        self.checkpoint("complete")
        totals = (summary(1, "alpha", w.OLD, w.LIVE, view=True, added=2, modified=1)
                  + summary(1, "zulu", w.OLD, w.LIVE, view=True, modified=1))
        self.watch(*flags, "--summary", polls=1, expected=totals)

    def stage(self, folder, relative, names):
        # One directory rename presents the complete batch to the next poll.
        staged = self.base / folder
        live = self.live / "alpha" / relative
        entries = {}
        for name in names:
            key = ("alpha", relative.encode() + b"/" + name)
            entries[key] = w.file(b"payload:" + name)
            w.write(staged / os.fsdecode(name), entries[key])
        return entries, lambda: staged.rename(live)

    def cumulative(self, compact):
        hidden, hide = self.stage("hidden", "src/hidden/batch", (b"one.txt", b"two.txt"))
        visible, show = self.stage("visible", "src/batch", (b"1.txt", b"2.txt", b"\xff.txt"))
        second = {**w.LIVE, **hidden}
        final = {**second, **visible}
        # The resume contributes two, the hidden poll contributes zero, then
        # all three final additions are reported. Neither visible poll alone
        # meets four, and a summary emits only two rows over the whole run.
        if compact:
            expected = (summary(1, "alpha", w.OLD, w.LIVE, view=True, added=2)
                        + summary(3, "alpha", second, final, view=True, added=3))
        else:
            expected = w.batch(1, [w.ADD, w.RAW]) + w.batch(3, visible, second, final)
        states = ((1, w.LIVE), (2, second), (3, final))
        self.record("session", w.OLD, states, *w.RESUME, *VIEW, "--label", "alpha",
                    "--event", "added", "--max-events=4", "--duration-ms", w.DAY,
                    "--idle-ms", w.DAY, "--check", *(("--summary",) if compact else ()),
                    polls=3, cap=5, expected=expected, status=1, after=(hide, show),
                    counts=tuple(len(tree) for _, tree in states))

    def test_selected_events_accumulate_across_a_hidden_poll(self):
        self.cumulative(False)

    def test_summary_counts_paths_and_records_hidden_poll(self):
        self.cumulative(True)

    def test_settlement_precedes_the_event_limit(self):
        # The first observation produces candidates only. The maximum delay
        # settles them at the next observation despite a day-long quiet period.
        self.watch(*w.RESUME, "--max-events", "2", "--check", "--event", "added",
                   "--max-delay-ms", "1", "--checkpoint", "settled", quiet=w.DAY,
                   cap=5, polls=2, status=1, expected=w.batch(2, [w.ADD, w.RAW]))
        self.checkpoint("settled")

    def test_idle_and_scan_caps_can_finish_below_the_event_limit(self):
        self.watch(*w.RESUME, "--max-events", "1", "--check", "--summary", "--idle-ms", "1",
                   "--duration-ms", w.DAY, "--label", "empty", "--checkpoint", "idle",
                   polls=2, cap=5)
        self.checkpoint("idle")
        self.watch(*w.FRESH, "--max-events", "1", "--duration-ms", w.DAY, "--check",
                   polls=3, cap=3)
        self.watch(*w.RESUME, "--max-events", "1", "--only", "src/mode.txt",
                   "--ignore-mode", "--check", polls=3, cap=3)
        # A report still sets status 1 when the scan cap wins.
        self.watch(*w.RESUME, "--max-events", MAX, "--event", "removed", "--check",
                   "--duration-ms", w.DAY, "--idle-ms", w.DAY, polls=3, cap=3, status=1,
                   expected=w.batch(1, [w.DROP]))


if __name__ == "__main__":
    unittest.main()

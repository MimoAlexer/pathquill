"""Run python3 -B tests/watch_capacity.py ./pathquill -v. Generated roots only."""

import json
import os
import subprocess
import unittest

import watch_bounds as bounds
from watch_bounds import MAX, VIEW, summary, w
from watch_summary import delta


PENDING, SETTLED = "--limit-pending", "--limit-settled"
CHANGES = {w.ADD, w.RAW, w.DROP, w.TYPE, w.MODE, w.CHANGED, w.HIDDEN, w.OTHER}
TOTAL = str(len(CHANGES))
VISIBLE = (*VIEW, "--label", "alpha", "--event", "added", "--ignore-mode",
           "--summary", "--check", "--max-events", "1")


class WatchCapacity(unittest.TestCase):
    setUp = bounds.WatchBounds.setUp
    private = bounds.WatchBounds.private
    watch = bounds.WatchBounds.watch
    record = bounds.WatchBounds.record
    stage = bounds.WatchBounds.stage

    def observe(self, *args, quiet="0", polls=1, entries=len(w.LIVE), expected=b"",
                status=0, failed=None):
        cmd = [w.CLI, "watch", *w.BIND, "--stats", "--scans", str(polls), "--interval-ms", "25",
               "--debounce-ms", quiet, *args]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, cwd=self.base,
                              capture_output=True, timeout=8)
        self.assertEqual(proc.returncode, 2 if failed else status, (cmd, proc.stderr))
        self.assertEqual(proc.stdout, expected, cmd)
        lines = proc.stderr.splitlines()
        # Each complete observation has a scan record, even when a capacity
        # check rejects that observation before the first event is published.
        self.assertGreaterEqual(len(lines), polls)
        for i, line in enumerate(lines[:polls], 1):
            row = json.loads(line)
            self.assertEqual((row["schema"], row["scan"], row["entries"], row["roots"]),
                             ("pathquill.scan.v1", i, entries, len(w.ROOTS)))
        diagnostic = b"\n".join(lines[polls:])
        if failed:
            self.assertIn(failed.encode(), diagnostic)
            self.assertNotIn(b"pathquill.scan.v1", diagnostic)
        else:
            self.assertEqual(diagnostic, b"")
        self.assertEqual((self.base / "base").read_bytes(), w.snapshot(w.OLD))

    def test_zero_and_maximum(self):
        both = (PENDING, "0", SETTLED, "0")
        self.observe(*w.FRESH, *both, "--check", "--checkpoint", "current")
        self.private(self.base / "current", w.snapshot(w.LIVE))
        self.observe("--from", "current", *both, "--check", polls=2)
        self.observe(*w.RESUME, PENDING, MAX, f"{SETTLED}={MAX}", "--check", status=1,
                     expected=w.batch(1, CHANGES))
        # Candidates under a day-long quiet period have not settled yet.
        self.observe(*w.RESUME, PENDING, TOTAL, SETTLED, "0", "--check", quiet=w.DAY)

    def test_equal_counts_allow_full_batch_and_complete_saves(self):
        # Eight underlying edits settle, while two visible additions exceed
        # the graceful report threshold and produce one complete summary.
        for name, flag, data, quiet, polls in (
            ("all.pq", "--checkpoint", w.snapshot(w.LIVE), "0", 1),
            ("all.delta", "--delta-output", delta(w.OLD, w.LIVE), w.DAY, 2),
        ):
            opts = ("--max-delay-ms", "1") if polls == 2 else ()
            row = summary(polls, "alpha", w.OLD, w.LIVE, view=True, added=2)
            self.observe(*w.RESUME, *VISIBLE, PENDING, TOTAL if polls == 2 else "0",
                         SETTLED, TOTAL, flag, name, *opts, polls=polls, quiet=quiet,
                         expected=row, status=1)
            self.private(self.base / name, data)

    def test_hidden_overflow_preempts_reports_and_saves(self):
        before = set(self.base.iterdir())
        too_low = str(len(CHANGES) - 1)
        for failed, quiet, polls, flags in (
            (SETTLED, "0", 1, (*VISIBLE, "--checkpoint", "never.pq")),
            (PENDING, w.DAY, 1, ("--check", "--label", "empty", "--delta-output", "never.delta")),
            (SETTLED, w.DAY, 2, ("--max-delay-ms", "1", PENDING, TOTAL, "--check",
                                 "--ignore-mode", "--delta-output", "later.delta")),
        ):
            with self.subTest(limit=failed, polls=polls):
                self.observe(*w.RESUME, failed, too_low, *flags, quiet=quiet, polls=polls,
                             failed=failed)
                self.assertEqual(set(self.base.iterdir()), before)

    def test_mode_only_change_and_resumed_recording_base(self):
        old = {**w.LIVE, w.MODE: w.OLD[w.MODE]}
        (self.base / "chmod").write_bytes(w.snapshot(old))
        for flag, quiet in ((PENDING, w.DAY), (SETTLED, "0")):
            folder = self.base / flag[2:]
            folder.mkdir()
            self.observe("--from", "chmod", "--ignore-mode", "--check", flag, "0",
                         "--record-steps", folder, failed=flag, quiet=quiet)
            self.assertEqual(list(folder.iterdir()), [folder / "base.pq"])
            self.private(folder / "base.pq", w.snapshot(old))

    def test_directory_file_and_dangling_link_are_three_paths(self):
        (self.base / "previous").write_bytes(w.snapshot(w.LIVE))
        path = self.live / "alpha" / "bundle.txt"
        path.mkdir()
        path.chmod(0o750)
        w.write(path / "child.txt", w.file(b"payload"))
        os.symlink(b"absent-\xff", os.fsencode(path / "link.txt"))
        now = {**w.LIVE, ("alpha", b"bundle.txt"): ("dir", 0o750, None),
               ("alpha", b"bundle.txt/child.txt"): w.file(b"payload"),
               ("alpha", b"bundle.txt/link.txt"): ("symlink", 0o777, b"absent-\xff")}
        flags = ("--from", "previous", "--check", "--summary")
        for flag, quiet in ((SETTLED, "0"), (PENDING, w.DAY)):
            self.observe(*flags, flag, "2", failed=flag, quiet=quiet, entries=len(now))
        self.observe(*flags, PENDING, "3", SETTLED, "3", "--max-delay-ms", "1",
                     quiet=w.DAY, polls=2, entries=len(now), status=1,
                     expected=summary(2, "alpha", w.LIVE, now, added=3))

    def test_settled_budget_resets_and_keeps_the_last_complete_prefix(self):
        previous = w.LIVE.copy()
        del previous[w.ADD]
        (self.base / "one-change").write_bytes(w.snapshot(previous))
        one, add_one = self.stage("one", "src/one", (b"added.txt",))
        two, add_two = self.stage("two", "src/two", (b"a.txt", b"\xff.txt"))
        second = {**w.LIVE, **one}
        rows = w.batch(1, [w.ADD], previous, w.LIVE) + w.batch(2, one, w.LIVE, second)
        self.record("prefix", previous, [(1, w.LIVE), (2, second)], "--from", "one-change",
                    PENDING, "0", SETTLED, "1", "--check", "--max-events", "3",
                    polls=3, cap=4, status=2, expected=rows, after=(add_one, add_two),
                    counts=(len(w.LIVE), len(second), len(second) + len(two)))

    def mixed(self, count, fail):
        # Scan 2 has eight ready edits plus a distinct new pending batch.
        # Overflow must suppress even the ready subset. Equality lets scan 3
        # record both batches together after all hidden additions settle.
        hidden, show = self.stage("hidden", "src/hidden/group",
                                  tuple(f"{i}.txt".encode() for i in range(count)))
        final = {**w.LIVE, **hidden}
        edits = [] if fail else [(3, final)]
        rows = b"" if fail else w.batch(2, [w.ADD, w.RAW])
        self.record("mixed", w.OLD, edits, *w.RESUME, *VIEW, "--event", "added",
                    "--check", PENDING, TOTAL, SETTLED, TOTAL, "--max-delay-ms", "1",
                    quiet=w.DAY, polls=2 if fail else 3, cap=3, status=2 if fail else 1,
                    expected=rows, after=(show,), counts=(len(w.LIVE), len(final), len(final)))

    def test_joint_poll_both_limits_exact(self):
        self.mixed(len(CHANGES), False)

    def test_joint_poll_pending_overflow(self):
        self.mixed(len(CHANGES) + 1, True)

    def test_unsigned_values_and_repetition(self):
        for flag in (PENDING, SETTLED):
            bad = [(flag, value) for value in ("-1", "+1", " 1", "0x1", "1.5", str(1 << 64))]
            bad.extend(((flag + "=",), (flag, "1", flag + "=1")))
            for options in bad:
                with self.subTest(options=options):
                    proc = subprocess.run([w.CLI, "watch", *w.BIND, "--stats", "--scans", "1",
                                           *options], cwd=self.base, capture_output=True,
                                          stdin=subprocess.DEVNULL, timeout=8)
                    self.assertEqual((proc.returncode, proc.stdout), (2, b""))
                    self.assertTrue(proc.stderr)
                    self.assertNotIn(b"pathquill.scan.v1", proc.stderr)


if __name__ == "__main__":
    unittest.main()

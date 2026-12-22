"""Run python3 -B tests/debounce_stats.py ./pathquill -v. Generated watch roots only."""

import json
import os
import select
import subprocess
import unittest

import watch_report as w
from watch_summary import VIEW, summary


FLAG = "--debounce-stats"


def metric(scan, *, started=0, updated=0, canceled=0, pending=0, settled=0, forced=0, selected=0):
    return w.line(dict(schema="pathquill.debounce.v1", scan=scan, started=started,
                       updated=updated, canceled=canceled, pending=pending, settled=settled,
                       forced=forced, selected=selected))


class DebounceStats(unittest.TestCase):
    setUp = w.WatchReports.setUp
    checkpoint = w.WatchReports.checkpoint

    def watch(self, *args, metrics, expected=b"", status=0, quiet="0", stats=False,
              after=(), failed=None, entries=None, cap=None):
        polls = len(metrics) + int(bool(failed))
        opts = ["--stats"] if stats else []
        cmd = [w.CLI, "watch", *w.BIND, FLAG, *opts, "--scans", str(cap or polls),
               "--interval-ms", "270" if after else "25", "--debounce-ms", quiet, *args]
        proc = subprocess.Popen(cmd, cwd=self.base, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)

        def read():
            self.assertTrue(select.select([proc.stderr], [], [], 5)[0], "missing metric")
            line = proc.stderr.readline()
            self.assertTrue(line.endswith(b"\n"), (cmd, line))
            return line

        try:
            for i in range(polls):
                if stats:
                    scan = json.loads(read())
                    self.assertEqual((scan["schema"], scan["scan"]), ("pathquill.scan.v1", i + 1))
                    if entries is not None:
                        self.assertEqual(scan["entries"], entries[i])
                if i < len(metrics):
                    self.assertEqual(read(), metrics[i], cmd)
                # Synchronize mutations on complete debounce rows, never startup sleeps.
                if i < len(after):
                    after[i]()
            rows, tail = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 2 if failed else status, (cmd, tail))
            self.assertEqual(rows, expected)
            if failed:
                self.assertIn(failed.encode(), tail)
                self.assertNotIn(b"pathquill.debounce.v1", tail)
                self.assertNotIn(b"pathquill.scan.v1", tail)
                self.assertNotIn(b"pathquill: ready", tail.splitlines())
            else:
                self.assertEqual(tail, b"")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            proc.stdout.close()
            proc.stderr.close()

    def test_fresh_empty_and_unchanged(self):
        self.watch(*w.FRESH, "--check", metrics=[metric(1), metric(2)])
        self.watch("--include", "none", "--check", stats=True, metrics=[metric(1)], entries=[0])
        (self.base / "current").write_bytes(w.snapshot(w.LIVE))
        self.watch("--from", "current", stats=True, metrics=[metric(1)], entries=[len(w.LIVE)])

    def test_counts_include_hidden_changes_and_summary_counts_paths(self):
        args = (*w.RESUME, *VIEW, "--label", "alpha", "--event", "added", "--event", "modified",
                "--ignore-mode", "--max-events", "2", "--check")
        first = metric(1, started=8, settled=8, selected=3)
        self.watch(*args, metrics=[first], cap=4, expected=w.batch(1, [w.ADD, w.RAW, w.CHANGED]),
                   status=1)
        self.watch(*args, "--summary", stats=True, metrics=[first], cap=4, status=1,
                   expected=summary(1, "alpha", w.OLD, w.LIVE, view=True, added=2, modified=1))
        # A captured directory joins the changed files, symlink and removed path.
        (self.live / "zulu" / "folder.txt").mkdir()
        self.watch(*w.RESUME, "--label", "empty", "--check",
                   metrics=[metric(1, started=9, settled=9), metric(2)])

    def test_quiet_completion_beats_simultaneous_delay_expiry(self):
        for quiet, forced in (("1", 0), (w.DAY, 8)):
            with self.subTest(quiet=quiet):
                self.watch(*w.RESUME, "--event", "replaced", "--event", "removed", "--check",
                           "--max-delay-ms", "1", quiet=quiet, stats=True, status=1,
                           metrics=[metric(1, started=8, pending=8),
                                    metric(2, settled=8, forced=forced, selected=2), metric(3)],
                           expected=w.batch(2, [w.TYPE, w.DROP]))

    def stage(self, name, key, entry):
        path = self.base / name
        w.write(path, entry)
        return lambda: path.replace(self.live / key[0] / os.fsdecode(key[1]))

    def test_pending_update_and_reversions_without_settlement(self):
        raw = self.live / w.RAW[0] / os.fsdecode(w.RAW[1])
        modify = self.stage("modify", w.OTHER, w.file(b"different"))
        restore = self.stage("restore", w.OTHER, w.LIVE[w.OTHER])
        replace = self.stage("replace", w.RAW, ("symlink", 0o777, b"other-\xff"))
        undo = self.stage("undo", w.RAW, w.LIVE[w.RAW])
        # An unchanged candidate is still pending. Replacing a pending deletion
        # with a symlink updates it. Recreating the original file cancels it.
        self.watch(*w.FRESH, "--check", "--checkpoint", "clean", quiet=w.DAY,
                   after=(lambda: (modify(), raw.rename(self.base / "removed")), lambda: None,
                          lambda: (restore(), replace()), undo),
                   metrics=[metric(1), metric(2, started=2, pending=2), metric(3, pending=2),
                            metric(4, updated=1, canceled=1, pending=1), metric(5, canceled=1)])
        self.checkpoint("clean")

    def test_updated_candidate_can_settle_in_the_same_poll(self):
        late = ("zulu", b"late.txt")
        final = {**w.LIVE, w.MODE: w.OLD[w.MODE], w.DROP: w.OLD[w.DROP],
                 w.RAW: ("symlink", 0o777, b"changed-\x80"), late: w.file(b"delayed")}
        actions = [self.stage(f"change {i}", key, final[key])
                   for i, key in enumerate((w.MODE, w.DROP, w.RAW, late))]

        def change():
            for action in actions:
                action()

        self.watch(*w.RESUME, "--event", "added", "--label", "alpha", "--check",
                   "--max-delay-ms", "1", "--checkpoint", "complete", stats=True, quiet=w.DAY,
                   after=(change,), status=1, expected=w.batch(2, [w.ADD, w.RAW], w.OLD, final),
                   entries=[len(w.LIVE), len(final), len(final)],
                   metrics=[metric(1, started=8, pending=8),
                            metric(2, started=1, updated=1, canceled=2, pending=1, settled=6,
                                   forced=6, selected=2),
                            metric(3, settled=1, forced=1)])
        self.checkpoint("complete", final)

    def test_rejected_observation_has_no_debounce_row(self):
        self.watch(*w.RESUME, "--limit-pending", "7", metrics=[], quiet=w.DAY, stats=True,
                   failed="--limit-pending")
        self.watch(*w.RESUME, "--limit-settled", "7", metrics=[], failed="--limit-settled")
        self.watch(*w.RESUME, "--limit-settled", "7", "--max-delay-ms", "1", quiet=w.DAY,
                   stats=True, metrics=[metric(1, started=8, pending=8)], failed="--limit-settled")

    def test_flag_scope_and_repetition(self):
        for args in (("watch", "--scans", "1", FLAG), ("snapshot",), ("check", "base")):
            proc = subprocess.run([w.CLI, *args, *w.BIND, FLAG], cwd=self.base, capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=8)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            self.assertTrue(proc.stderr)
            self.assertNotIn(b"pathquill.debounce.v1", proc.stderr)


if __name__ == "__main__":
    unittest.main()

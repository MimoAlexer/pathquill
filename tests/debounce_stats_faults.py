"""Debounce diagnostics must describe accepted observations and guard writes."""

import json
import os
import subprocess
import unittest

import watch_bounds_faults as w


class DebounceStatsFaults(unittest.TestCase):
    setUp = w.WatchBoundsFaults.setUp
    run_cli = w.WatchBoundsFaults.run_cli

    def test_closed_diagnostic_receiver_prevents_events_and_final_saves(self):
        common = ("watch", *w.ROOT, "--debounce-stats", "--debounce-ms=0", "--scans=1", "--check")
        dest = self.home / "new"
        for flags in (("--checkpoint", dest), ("--from=base.pq", "--delta-output", dest),
                      ("--from=base.pq", "--summary", "--checkpoint", dest),
                      ("--from=base.pq", "--stats", "--checkpoint", dest)):
            with self.subTest(flags=flags):
                read, write = os.pipe()
                os.close(read)
                with os.fdopen(write, "wb") as sink:
                    p = subprocess.run([w.CLI, *common, *flags], cwd=self.home, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=sink, timeout=10)
                self.assertEqual((p.returncode, p.stdout), (2, b""))
                self.assertFalse(dest.exists())

    def test_failed_first_metric_blocks_fresh_recording(self):
        folder = self.home / "fresh"
        folder.mkdir()
        read, write = os.pipe()
        os.close(read)
        with os.fdopen(write, "wb") as sink:
            p = subprocess.run([w.CLI, "watch", *w.ROOT, "--debounce-stats", "--scans=1",
                                "--record-steps", folder], cwd=self.home, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=sink, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""))
        self.assertEqual(list(folder.iterdir()), [])

    def test_recovery_does_not_count_as_an_edit_or_cancel_a_deadline(self):
        self.live.write_bytes(b"PQFIX:later:3\nfixed candidate")
        p = subprocess.run([w.SLOW, "watch", *w.ROOT, "--from=base.pq", "--debounce-stats", "--stats",
                            "--interval-ms=40", "--debounce-ms=60000", "--max-delay-ms=1",
                            "--unstable-retries=1", "--scans=2", "--check", "--checkpoint", "settled"],
                           cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, timeout=12)
        self.assertEqual(p.returncode, 1, p.stderr)
        first, start, second, finish = map(json.loads, p.stderr.splitlines())
        self.assertEqual([first["retries"], second["retries"]], [0, 3])
        self.assertEqual((start["started"], start["pending"]), (1, 1))
        self.assertEqual(finish, dict(schema="pathquill.debounce.v1", scan=2, started=0,
                                      updated=0, canceled=0, pending=0, settled=1, forced=1, selected=1))
        self.assertEqual(json.loads(p.stdout)["scan"], 2)
        self.assertEqual((self.home / "settled").read_bytes(), self.run_cli("snapshot", *w.ROOT).stdout)

    def test_no_debounce_metric_for_exhausted_scan_recovery(self):
        self.live.write_bytes(b"PQFIX:short:4\nbusy")
        p = subprocess.run([w.SLOW, "watch", *w.ROOT, "--debounce-stats", "--scans=1",
                            "--from=base.pq", "--unstable-retries=1", "--delta-output", "invalid"],
                           cwd=self.home, capture_output=True, stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""), p.stderr)
        self.assertNotIn(b"pathquill.debounce", p.stderr)
        self.assertNotIn(b"pathquill: ready", p.stderr)
        self.assertFalse((self.home / "invalid").exists())

    def test_pending_last_scan_remains_visible_when_a_checkpoint_is_refused(self):
        p = self.run_cli("watch", *w.ROOT, "--from", "base.pq", "--scans=1", "--debounce-stats",
                         "--debounce-ms=60000", "--checkpoint", "pending", status=2)
        raw, warning = p.stderr.splitlines()
        self.assertEqual(json.loads(raw)["pending"], 1)
        self.assertIn(b"unsettled", warning)
        self.assertFalse((self.home / "pending").exists())


if __name__ == "__main__":
    unittest.main()

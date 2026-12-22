"""Resumption, held deadlines and rejected polls under --wait-settled."""

import json
import select
import subprocess
import unittest

import watch_bounds_faults as w


class WaitSettledFaults(unittest.TestCase):
    setUp = w.WatchBoundsFaults.setUp
    run_cli = w.WatchBoundsFaults.run_cli

    def test_extended_scan_retry_restarts_the_quiet_interval(self):
        self.live.write_bytes(b"PQFIX:later:3\nedited")
        command = [w.SLOW, "watch", *w.ROOT, "--from", "base.pq", "--wait-settled",
                   "--checkpoint", "complete.pq", "--check", "--unstable-retries=1",
                   "--stats", "--debounce-stats", "--scans=5", "--interval-ms=45", "--debounce-ms=1"]
        p = subprocess.run(command, cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, 1, p.stderr)
        metrics = list(map(json.loads, p.stderr.splitlines()))
        self.assertEqual([r["retries"] for r in metrics[::2]], [0, 3, 0])
        self.assertEqual([(r["started"], r["pending"], r["settled"]) for r in metrics[1::2]],
                         [(1, 1, 0), (0, 1, 0), (0, 0, 1)])
        self.assertEqual(json.loads(p.stdout)["scan"], 3)
        self.assertEqual((self.home / "complete.pq").read_bytes(), self.run_cli("snapshot", *w.ROOT).stdout)

    def test_interruption_never_turns_a_pending_value_into_a_checkpoint(self):
        command = [w.CLI, "watch", *w.ROOT, "--from", "base.pq", "--wait-settled",
                   "--checkpoint", "incomplete", "--debounce-stats", "--scans=3",
                   "--interval-ms=2500", "--debounce-ms=60000"]
        with subprocess.Popen(command, cwd=self.home, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            self.assertTrue(select.select([p.stderr], [], [], 8)[0])
            first = json.loads(p.stderr.readline())
            self.assertEqual(first["pending"], 1)
            p.terminate()
            data, warning = p.communicate(timeout=8)
        self.assertEqual((p.returncode, data), (2, b""), warning)
        self.assertIn(b"unsettled", warning)
        self.assertFalse((self.home / "incomplete").exists())

    def test_capacity_errors_never_count_as_settled(self):
        for flag, quiet in (("--limit-settled", "0"), ("--limit-pending", "60000")):
            p = self.run_cli("watch", *w.ROOT, "--from", "base.pq", "--wait-settled",
                             "--debounce-stats", "--scans=3", "--interval-ms=25", "--debounce-ms",
                             quiet, flag, "0", "--checkpoint", "bad", status=2)
            self.assertIn(flag.encode(), p.stderr)
            self.assertNotIn(b"pathquill.debounce.v1", p.stderr)
            self.assertFalse((self.home / "bad").exists())

    def test_explicit_delta_chain_uses_the_replayed_baseline(self):
        current = self.run_cli("snapshot", *w.ROOT, "--output", "current.pq")
        self.assertEqual(current.stdout, b"")
        self.run_cli("delta", "base.pq", "current.pq", "--output", "edit.delta")
        p = self.run_cli("watch", *w.ROOT, "--from", "base.pq", "--step", "edit.delta",
                         "--wait-settled", "--check", "--debounce-stats", "--scans=4",
                         "--interval-ms=20", "--delta-output", "nothing.delta")
        self.assertEqual(p.stdout, b"")
        self.assertEqual(json.loads(p.stderr)["pending"], 0)
        identity = self.run_cli("delta", "current.pq", "current.pq").stdout
        self.assertEqual((self.home / "nothing.delta").read_bytes(), identity)

    def test_cli_scope(self):
        self.run_cli("watch", *w.ROOT, "--from", "base.pq", "--scans=1",
                     "--wait-settled=yes", status=2)
        self.run_cli("snapshot", *w.ROOT, "--wait-settled", status=2)
        self.run_cli("check", *w.ROOT, "base.pq", "--wait-settled", status=2)
        self.run_cli("history", "base.pq", "base.pq", "--wait-settled", status=2)


if __name__ == "__main__":
    unittest.main()

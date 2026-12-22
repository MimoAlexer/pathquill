"""Failed capacity checks retain only complete observations and saved steps."""

import json
import select
import subprocess
import unittest

import watch_bounds_faults as fixtures


class WatchCapacityFaults(unittest.TestCase):
    setUp = fixtures.WatchBoundsFaults.setUp
    run_cli = fixtures.WatchBoundsFaults.run_cli

    def test_refusal_after_a_durable_step_does_not_leak_a_visible_change(self):
        # The first live capture differs from the baseline by one edit.
        # Wait for the first report, then introduce one visible and one
        # hidden edit. The hidden path sorts after the visible one.
        expected = self.run_cli("snapshot", *fixtures.ROOT).stdout
        session = self.home / "session"
        session.mkdir()
        command = [fixtures.CLI, "watch", *fixtures.ROOT, "--from", "base.pq", "--stats",
                   "--scans=2", "--interval-ms=550", "--debounce-ms=0", "--check", "--summary",
                   "--only=version", "--limit-settled=1", "--limit-pending=0", "--record-steps", session]
        with subprocess.Popen(command, cwd=self.home, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            self.assertTrue(select.select([child.stdout], [], [], 8)[0])
            first = json.loads(child.stdout.readline())
            self.live.write_bytes(b"second")
            (self.live.parent / "zz-hidden").write_bytes(b"hidden")
            rest, messages = child.communicate(timeout=10)
        self.assertEqual((first["scan"], first["changes"], first["modified"]), (1, 1, 1))
        self.assertEqual((child.returncode, rest), (2, b""), messages)
        a, b, failure = messages.splitlines()
        self.assertEqual([json.loads(line)["scan"] for line in (a, b)], [1, 2])
        self.assertIn(b"--limit-settled", failure)
        self.assertEqual(sorted(p.name for p in session.iterdir()),
                         ["base.pq", "step-00000000000000000001.delta"])
        self.assertEqual(self.run_cli("replay", "--recording", session).stdout, expected)
        self.assertEqual((session / "base.pq").read_bytes(), self.original)

    def test_extended_scan_recovery_still_checks_capacity_once(self):
        # Three short reads discard failed scans before the successful
        # attempt. The poll must report statistics but no partial result.
        self.live.write_bytes(b"PQFIX:short:3\ncurrent")
        for limit, delay in (("--limit-settled", "0"), ("--limit-pending", "60000")):
            command = [fixtures.SLOW, "watch", *fixtures.ROOT, "--from", "base.pq",
                       "--stats", "--unstable-retries=1", "--scans=1", "--debounce-ms", delay,
                       "--delta-output", "no-delta", limit, "0"]
            child = subprocess.run(command, cwd=self.home, capture_output=True, timeout=10,
                                   stdin=subprocess.DEVNULL)
            self.assertEqual((child.returncode, child.stdout), (2, b""), child.stderr)
            raw, failure = child.stderr.splitlines()
            stats = json.loads(raw)
            self.assertEqual((stats["scan"], stats["retries"]), (1, 3))
            self.assertIn(limit.encode(), failure)
            self.assertFalse((self.home / "no-delta").exists())

    def test_a_busy_scan_takes_precedence_over_any_pending_limit(self):
        self.live.write_bytes(b"PQFIX:short:4\nunstable")
        result = subprocess.run([fixtures.SLOW, "watch", *fixtures.ROOT, "--from", "base.pq",
                                 "--stats", "--scans=1", "--unstable-retries=1",
                                 "--limit-pending=0", "--checkpoint", "no-save"],
                                cwd=self.home, capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
        self.assertEqual((result.returncode, result.stdout), (2, b""), result.stderr)
        self.assertNotIn(b"--limit-pending", result.stderr)
        self.assertNotIn(b"pathquill.scan.v1", result.stderr)
        self.assertFalse((self.home / "no-save").exists())


if __name__ == "__main__":
    unittest.main()

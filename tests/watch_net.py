"""Watch through several settled transitions and compare exact endpoint deltas."""

import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1)).resolve(strict=True)
ROOT = ("--root", "build=tree")
RESUME = ("watch", *ROOT, "--from", "base", "--delta-output", "out/step", "--stats",
          "--debounce-ms", "0", "--check")


class WatchNet(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-net-")
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.tree = self.home / "tree"
        self.tree.mkdir()
        (self.home / "out").mkdir()
        self.target = self.home / "out" / "step"
        self.visible = self.tree / "visible"
        self.hidden = self.tree / "hidden"
        self.transient = self.tree / "stage"
        self.visible.write_bytes(b"original")
        self.hidden.write_bytes(b"initial")
        self.run_cli("snapshot", *ROOT, "--output", "base")
        self.base = (self.home / "base").read_bytes()

    def run_cli(self, *args):
        p = subprocess.run([CLI, *args], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=12)
        self.assertEqual((p.returncode, p.stderr), (0, b""), args)
        return p.stdout

    def compare(self, count):
        final = self.run_cli("snapshot", *ROOT)
        (self.home / "end").write_bytes(final)
        expected = self.run_cli("delta", "base", "end")
        self.assertEqual(self.target.read_bytes(), expected)
        self.assertEqual(json.loads(expected.splitlines()[0])["changes"], count)
        self.assertEqual(self.run_cli("replay", "base", self.target), final)
        self.assertEqual((self.home / "base").read_bytes(), self.base)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def observe(self, *args, changes=(), status=1, terminate=False):
        # Start every edit after a complete scan and before the next poll.
        # No guessed launch delays. Each test has a hard poll and time bound.
        interval = "2000" if terminate else "400"
        scans = 2 if terminate else len(changes) + 1
        command = [CLI, *RESUME, "--interval-ms", interval, "--scans", str(scans), *args]
        p = subprocess.Popen(command, cwd=self.home, stdin=subprocess.DEVNULL, bufsize=0,
                             stderr=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            for step, edit in enumerate(changes, 1):
                self.assertTrue(select.select([p.stderr], [], [], 8)[0], "missing scan record")
                row = json.loads(p.stderr.readline())
                self.assertEqual(row["scan"], step)
                self.assertFalse(self.target.exists())
                edit()
            if terminate:
                # Wait for flushed change output before requesting a clean stop.
                self.assertTrue(select.select([p.stdout], [], [], 8)[0], "missing watch event")
                p.send_signal(signal.SIGTERM)
            out, err = p.communicate(timeout=12)
            self.assertEqual(p.returncode, status, (command, out, err))
            if status == 2:
                self.assertIn(b"pathquill: ", err)
            else:
                last = [json.loads(line) for line in err.splitlines()]
                self.assertEqual([r["scan"] for r in last], [len(changes) + 1])
            return [(r["scan"], r["path"], r["event"])
                    for r in map(json.loads, out.splitlines())]
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
            p.stderr.close()
            p.stdout.close()

    def test_hidden_net_changes_survive_visible_reversions(self):
        self.visible.write_bytes(b"first")
        self.transient.write_bytes(b"temporary")
        self.hidden.write_bytes(b"intermediate")

        def edit():
            self.visible.write_bytes(b"second")
            self.transient.rename(self.home / "parked")
            self.hidden.write_bytes(b"final")

        def restore():
            self.visible.write_bytes(b"original")

        rows = self.observe("--omit", "hidden", "--hash-cache", "--jobs", "2",
                            "--rehash-every", "2", changes=(edit, restore))
        self.assertEqual(rows, [(1, "stage", "added"), (1, "visible", "modified"),
                                (2, "stage", "removed"), (2, "visible", "modified"),
                                (3, "visible", "modified")])
        self.compare(1)
        self.assertEqual(json.loads(self.target.read_bytes().splitlines()[1])["path"], "hidden")

    def test_activity_status_survives_a_zero_change_delta(self):
        self.visible.write_bytes(b"changed")
        rows = self.observe(changes=(lambda: self.visible.write_bytes(b"original"),))
        self.assertEqual(rows, [(1, "visible", "modified"), (2, "visible", "modified")])
        self.compare(0)

    def test_clean_signal_stop_after_flushed_report(self):
        self.visible.write_bytes(b"done")
        self.assertEqual(self.observe(terminate=True), [(1, "visible", "modified")])
        self.compare(1)

    def test_late_destination_collision_is_never_overwritten(self):
        self.visible.write_bytes(b"update")
        self.observe(changes=(lambda: self.target.write_bytes(b"competing writer"),), status=2)
        self.assertEqual(self.target.read_bytes(), b"competing writer")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_broken_report_pipe_prevents_delta(self):
        self.visible.write_bytes(b"update")
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as pipe:
            p = subprocess.run([CLI, *RESUME, "--scans", "1"], cwd=self.home,
                               stdin=subprocess.DEVNULL, stdout=pipe, stderr=subprocess.PIPE,
                               timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"standard output", p.stderr)
        self.assertEqual(list(self.target.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

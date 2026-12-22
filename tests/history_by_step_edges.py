"""Numeric boundaries, late failures and atomic output for history --by-step."""

import json
from pathlib import Path
import resource
import subprocess
import tempfile
import unittest

import chain as wire


MAX_FILE = 2**63 - 1
MAX_TOTAL = 2**64 - 1
SELECT = ("--label", "alpha")
STEP_NAME = f"step-{MAX_TOTAL:020d}.delta"


def large(last):
    sizes = (MAX_FILE, MAX_FILE, last)
    return {("alpha", f"{i}.leaf".encode()): dict(wire.file(b"model"), size=n)
            for i, n in enumerate(sizes)}


class Chronology(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-steps-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.recording = self.home / "recording"
        self.recording.mkdir()
        for name, state in (("zero", {}), ("max", large(1)), ("over", large(2))):
            (self.home / name).write_bytes(wire.snapshot(state)[0])
        (self.recording / "base.pq").write_bytes(wire.snapshot({})[0])
        (self.recording / STEP_NAME).write_bytes(wire.patch({}, large(1)))
        (self.home / "drop").write_bytes(wire.patch(large(1), {}))
        (self.home / "over.delta").write_bytes(wire.patch({}, large(2)))

    def run_case(self, *args, code=2, limit=None):
        def cap():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        p = subprocess.run([wire.CLI, "history", "--by-step", "--check", *args],
                           stdin=subprocess.DEVNULL, capture_output=True, cwd=self.home,
                           timeout=15, preexec_fn=cap if limit is not None else None)
        self.assertEqual(p.returncode, code, (args, p.stderr))
        if code == 2:
            self.assertTrue(p.stderr)
            self.assertEqual(p.stdout, b"")
            self.assertEqual(list(self.out.iterdir()), [])
        else:
            self.assertEqual(p.stderr, b"")
        return p.stdout

    def test_signed_full_range_and_scan_from_recording_only(self):
        full = self.run_case(*SELECT, "zero", "max", "zero", code=1)
        pair = [json.loads(row) for row in full.splitlines()]
        self.assertEqual([(r["step"], r["scan"], r["files_delta"], r["bytes_delta"])
                          for r in pair], [(1, None, 3, MAX_TOTAL), (2, None, -3, -MAX_TOTAL)])
        for flags in ((), ("--stream-steps",)):
            steps = self.run_case(*SELECT, *flags, "zero", "--step", self.recording / STEP_NAME,
                                  "--step", "drop", code=1)
            self.assertEqual(steps, full)
            recorded = self.run_case(*SELECT, *flags, "--recording", self.recording, code=1)
            self.assertEqual(recorded, wire.line(dict(pair[0], scan=MAX_TOTAL)))

    def test_overflow_is_per_selected_transition_and_side(self):
        for args in (("over", "zero"), ("zero", "over"), ("zero", "max", "zero", "over"),
                     ("zero", "--step", "over.delta"),
                     ("--stream-steps", "zero", "--step", "over.delta")):
            with self.subTest(args=args):
                self.run_case(*args)
                self.run_case(*args, "--output", "out/invalid")
                quiet = self.run_case(*args, "--label", "empty", code=0)
                self.assertTrue(quiet)
                self.assertTrue(all(json.loads(line)["bytes_delta"] == 0
                                    for line in quiet.splitlines()))
        # An enormous unchanged set does not contribute to an edit's delta.
        change = self.run_case(*SELECT, "max", "over", code=1)
        self.assertEqual(json.loads(change)["bytes_delta"], 1)

    def test_late_failure_suppresses_even_quiet_labels(self):
        (self.home / "bad").write_bytes(wire.snapshot({})[0][:-1])
        (self.home / "bad.delta").write_bytes(wire.patch(large(1), {}, target="0" * 64))
        for args in (("zero", "max", "bad"),
                     ("zero", "--step", self.recording / STEP_NAME, "--step", "bad.delta"),
                     ("zero", "--stream-steps", "--step", self.recording / STEP_NAME,
                      "--step", "bad.delta")):
            for output in ((), ("--output", "out/result")):
                with self.subTest(args=args, output=output):
                    self.run_case(*args, "--label", "empty", *output)

    def test_option_conflicts_and_destination(self):
        for extra in (("--summary",), ("--by-step",), ("--by-step=no",), ("--stream-steps",),
                      ("--moves",), ("--event", "added"), ("--label", "missing")):
            self.run_case("zero", "max", *extra)
        self.run_case("--recording", self.recording, "--output", self.recording / "report")
        self.assertFalse((self.recording / "report").exists())

    def test_exact_limit_and_one_byte_short(self):
        args = ("zero", "max", "zero")
        rows = self.run_case(*args, code=1)
        self.run_case(*args, "--output", "out/short", limit=len(rows) - 1)
        self.assertEqual(self.run_case(*args, "--output", "out/full", limit=len(rows), code=1), b"")
        self.assertEqual((self.out / "full").read_bytes(), rows)


if __name__ == "__main__":
    unittest.main()

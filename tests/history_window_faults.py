"""Window selection must never bypass chain checks or metadata guards."""

import json
import subprocess
import unittest

import recording_faults as fixtures  # Consumes the binary and the rewind helper arguments.
import seal


w = fixtures.w
step = fixtures.step
SOURCE = fixtures.SOURCE
SAVE = fixtures.SAVE
STREAM = ("--stream-steps",)
HISTORY = ("history", *SOURCE)
MAX = (1 << 64) - 1


class HistoryWindowFaults(unittest.TestCase):
    setUp = fixtures.RecordingFaults.setUp
    reject = fixtures.RecordingFaults.reject
    paused = fixtures.RecordingFaults.paused

    def success(self, *args, status=0):
        p = subprocess.run([w.CLI, *HISTORY, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual((p.returncode, p.stderr), (status, b""), (args, p.stderr))
        return [json.loads(line) for line in p.stdout.splitlines()]

    def test_after_must_be_a_valid_bound_on_a_recording(self):
        for token in ("", "0x10", "1.2", "+2", "-1", str(MAX + 1)):
            self.reject(*HISTORY, "--after-scan=" + token, *SAVE)
        self.reject(*HISTORY, "--after-scan", "7", "--after-scan=81", *SAVE)
        self.reject(*HISTORY, "--after-scan=7", "--through-scan=6", *SAVE)
        self.reject("history", "archive/base.pq", "--step", "archive/" + step(7), "--after-scan=0")
        self.reject("history", "archive/base.pq", "archive/base.pq", "--after-scan", "1")
        for command in ("verify", "inspect", "links", "seal", "replay", "duplicates"):
            self.reject(command, *SOURCE, "--after-scan=0", *SAVE)

    def test_invalid_prior_state_cannot_be_hidden_by_a_quiet_window_or_repair(self):
        wrong = "e" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=wrong))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=wrong))
        (self.home / "ref").write_bytes(seal.seal_bytes(self.folder))
        for after in (7, 81, MAX):
            args = (*HISTORY, f"--after-scan={after}", "--check", "--expect-seal", "ref")
            self.reject(*args)
            self.reject(*args, "--summary", *STREAM)
            self.reject(*args, "--by-step", *STREAM)
            self.reject(*args, "--label", "empty", *STREAM, *SAVE)

    def test_seal_applies_to_the_full_prefix_and_the_upper_limit_excludes_later_bodies(self):
        (self.home / "early").write_bytes(seal.seal_bytes(self.folder, 7))
        (self.home / "final").write_bytes(seal.seal_bytes(self.folder))
        flags = ("--after-scan=7", "--through-scan=80")
        self.reject(*HISTORY, *flags, "--expect-seal", "final", *SAVE)
        self.reject(*HISTORY, "--after-scan=7", "--expect-seal", "early", *SAVE)
        (self.folder / step(81)).write_bytes(b"unread tail\n")
        for mode in ((), STREAM):
            self.assertEqual(self.success(*flags, "--expect-seal", "early", "--by-step", "--check", *mode), [])
            self.reject(*HISTORY, "--after-scan=81", "--expect-seal", "final", *mode, "--summary")

    def test_skipped_activity_cannot_overflow_window_totals(self):
        large = {("alpha", f"tree/payload-{i}".encode()): dict(w.file(b"large"), size=2**63 - 1)
                 for i in range(3)}
        b = w.update(self.a, puts=large)
        c = w.update(b, w.RAW)
        (self.folder / step(7)).write_bytes(w.patch(self.a, b))
        (self.folder / step(81)).write_bytes(w.patch(b, c))
        for mode in ((), STREAM):
            self.reject(*HISTORY, "--by-step", *mode, *SAVE)
            rows = self.success("--by-step", *mode, "--after-scan=8", "--check", status=1)
            self.assertEqual([(r["step"], r["scan"], r["root"], r["bytes_delta"]) for r in rows],
                             [(1, 81, "alpha", -5), (1, 81, "empty", 0), (1, 81, "zulu", 0)])

    def test_leading_member_replacement_invalidates_later_detail(self):
        def replace():
            old = self.folder / step(7)
            old.rename(self.home / "prior")
            old.write_bytes(self.files[step(7)])
        self.paused(replace, *HISTORY, "--after-scan=7", *STREAM, *SAVE)

    def test_skipped_suffix_still_participates_in_guard_for_an_empty_window(self):
        self.paused(lambda: (self.folder / step(81)).write_bytes(self.files[step(81)] + b"\n"),
                    *HISTORY, "--after-scan=7", "--through-scan=7", "--summary", *SAVE)


if __name__ == "__main__":
    unittest.main()

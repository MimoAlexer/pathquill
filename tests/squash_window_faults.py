"""Verify window compaction never weakens validation or publication guards."""

import subprocess
import unittest

import recording_faults as f
import seal


w, step, SAVE = f.w, f.step, f.SAVE
SOURCE = ("squash", *f.SOURCE)
STREAM = ("--stream-steps",)
REVERSE = ("--reverse",)


class SquashWindowFaults(unittest.TestCase):
    setUp = f.RecordingFaults.setUp
    reject = f.RecordingFaults.reject
    paused = f.RecordingFaults.paused

    def test_bounds_and_direction_are_scoped(self):
        for value in ("", "-1", "+1", "1.0", "0x01", str(2**64)):
            self.reject(*SOURCE, "--after-scan=" + value, *SAVE)
        for flags in (("--after-scan=9", "--through-scan=8"),
                      ("--after-scan=7", "--after-scan=7"),
                      ("--reverse", "--reverse"), ("--reverse=true",)):
            self.reject(*SOURCE, *flags, *SAVE)
        self.reject("squash", "archive/base.pq", "archive/" + step(7), "--after-scan=0", *SAVE)
        for command in ("replay", "verify", "history", "growth", "diff", "seal"):
            self.reject(command, *f.SOURCE, "--reverse", *SAVE)
        self.reject(*SOURCE, "--after-scan=7", "--reverse", "--output", "archive/other")
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, self.files)

    def test_wrong_start_digest_invalidates_even_an_empty_reverse_delta(self):
        wrong = "9" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=wrong))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=wrong))
        (self.home / "headers").write_bytes(seal.seal_bytes(self.folder))
        for after in (7, 81):
            for direction in ((), REVERSE):
                query = (*SOURCE, *direction, "--after-scan", str(after), "--expect-seal", "headers")
                self.reject(*query)
                self.reject(*query, *SAVE)
                self.reject(*query, *STREAM, *SAVE)

    def test_only_selected_prefix_bodies_are_read_and_seal_must_match(self):
        (self.home / "prefix").write_bytes(seal.seal_bytes(self.folder, 7))
        (self.home / "full").write_bytes(seal.seal_bytes(self.folder))
        (self.folder / step(81)).write_bytes(b"corrupt later input\n")
        query = (*SOURCE, "--after-scan=6", "--through-scan=79", "--reverse")
        self.reject(*query, "--expect-seal", "full", *SAVE)
        self.reject(*SOURCE, "--after-scan=7", "--reverse", *STREAM, *SAVE)
        self.reject(*SOURCE, "--after-scan=7", "--reverse")
        expected = w.patch(self.b, self.a)
        args = [w.CLI, *query, "--expect-seal", "prefix"]
        direct = subprocess.run(args, cwd=self.home, stdin=subprocess.DEVNULL,
                                check=True, capture_output=True, timeout=10)
        self.assertEqual((direct.stdout, direct.stderr), (expected, b""))
        saved = subprocess.run([*args, *STREAM, *SAVE], cwd=self.home, stdin=subprocess.DEVNULL,
                               check=True, capture_output=True, timeout=10)
        self.assertEqual((saved.stdout, saved.stderr), (b"", b""))
        self.assertEqual((self.out / "saved").read_bytes(), expected)

    def test_replaced_lower_member_blocks_streamed_reverse_output(self):
        def replace():
            early = self.folder / step(7)
            early.rename(self.home / "withdrawn")
            early.write_bytes(self.files[step(7)])
        self.paused(replace, *SOURCE, "--after-scan=7", "--reverse", *STREAM, *SAVE)

    def test_suffix_stamp_change_blocks_ordinary_output(self):
        self.paused(lambda: (self.folder / step(81)).write_bytes(b"later\n"),
                    *SOURCE, "--after-scan=6", "--through-scan=8", "--reverse")


if __name__ == "__main__":
    unittest.main()

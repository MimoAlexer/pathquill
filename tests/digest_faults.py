"""Digest selection must not bypass input checks or publication guards."""

import json
import subprocess
import unittest

import history_window_faults as window
from history_window_faults import SAVE, SOURCE, STREAM, step, w

SAMPLE = w.file(b"published")["sha256"]
MISS = "0" * 64
SMALL = ("--chunk-entries=1", *SAVE)


class DigestFaults(unittest.TestCase):
    setUp = window.HistoryWindowFaults.setUp
    reject = window.HistoryWindowFaults.reject
    paused = window.HistoryWindowFaults.paused

    def query(self, *args, status=0):
        p = subprocess.run([w.CLI, *args], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=12)
        self.assertEqual((p.returncode, p.stderr), (status, b""), args)
        return [json.loads(row) for row in p.stdout.splitlines()]

    def test_hidden_intermediate_damage_fails_even_for_a_digest_miss(self):
        bad = "b" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=bad))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=bad))
        for mode in ((), STREAM):
            for command, options in (("inspect", ("--largest", "2")), ("duplicates", ())):
                query = (command, *SOURCE, "--sha256", MISS, "--check", *mode)
                self.reject(*query)
                self.reject(*query, "--summary", *SAVE)
                self.reject(*query, *options, *SMALL)

    def test_matching_early_file_still_requires_end_of_snapshot(self):
        corrupt = self.home / "corrupt"
        items = w.update(self.a, puts={("alpha", b"0.leaf"): w.file(b"published"),
                                      ("alpha", b"1.leaf"): w.file(b"published")})
        corrupt.write_bytes(w.snapshot(items)[0] + b"malformed\n")
        for command in ("inspect", "duplicates"):
            args = (command, corrupt, "--sha256=" + SAMPLE, "--check")
            self.reject(*args)
            self.reject(*args, *SAVE)
            self.reject(*args, "--summary")

    def test_streamed_digest_hit_rechecks_the_recording(self):
        self.paused(lambda: (self.folder / step(7)).write_bytes(self.files[step(7)] + b"\n"),
                    "inspect", *SOURCE, "--sha256", SAMPLE.upper(), *STREAM, "--check",
                    "--largest=1", *SMALL)

    def test_symlink_target_equal_to_wanted_digest_never_counts_as_file(self):
        tree = {("alpha", b"wanted.leaf"): dict(kind="symlink", mode="0777", target=SAMPLE)}
        source = self.home / "link-only"
        source.write_bytes(w.snapshot(tree)[0])
        self.assertEqual(self.query("inspect", source, "--check", "--sha256", SAMPLE), [])
        link, = self.query("inspect", source, "--check", status=1)
        self.assertEqual((link["kind"], link["target"]), ("symlink", SAMPLE))
        self.assertEqual(self.query("duplicates", source, "--min-bytes=0", "--sha256", SAMPLE), [])

    def test_repeated_digests_do_not_count_one_file_twice(self):
        queries = ("--sha256", SAMPLE, "--sha256=" + SAMPLE.upper(), "--sha256", MISS, "--check")
        only, = self.query("inspect", *SOURCE, *STREAM, *queries, status=1)
        self.assertEqual(only["sha256"], SAMPLE)
        result, = self.query("duplicates", *SOURCE, *STREAM, *queries, "--summary")
        self.assertEqual((result["files"], result["groups"]), (1, 0))

    def test_scope(self):
        for command in ("growth", "history", "diff", "replay", "links", "seal", "verify"):
            self.reject(command, *SOURCE, "--sha256", SAMPLE, *SAVE)
        self.reject("inspect", *SOURCE, "--sha256")
        self.reject("inspect", *SOURCE, "--sha256", SAMPLE, "--check", "--check", *SAVE)
        self.reject("duplicates", *SOURCE, "--sha256", SAMPLE, "--output=archive/extra")


if __name__ == "__main__":
    unittest.main()

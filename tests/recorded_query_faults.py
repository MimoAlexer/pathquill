"""Invalid or changed recordings must never publish a partial query."""

import os
import subprocess
import unittest

import recording_faults as fixtures  # Reads the CLI and rewind helper arguments.
import seal


w = fixtures.w
step = fixtures.step
SOURCE = fixtures.SOURCE
SAVE = fixtures.SAVE
STREAM = ("--stream-steps",)
RANK = ("inspect", "--largest", "17", "--chunk-entries", "3")
QUERIES = (("inspect",), ("inspect", "--summary", "--label", "empty"),
           ("inspect", "--filters"), ("links", "--trace", "--status", "unresolved"),
           ("links", "--summary", "--only", "nothing"), ("diff",),
           ("diff", "--after-scan=7", "--summary", "--moves"),
           ("growth",), ("duplicates", "--summary"))


class RecordedQueryFaults(unittest.TestCase):
    setUp = fixtures.RecordingFaults.setUp
    paused = fixtures.RecordingFaults.paused
    reject = fixtures.RecordingFaults.reject

    def invalid(self, *extra):
        for args in QUERIES:
            with self.subTest(args=args):
                self.reject(*args, *SOURCE, *extra)
                self.reject(*args, *SOURCE, *extra, *STREAM, *SAVE)
        self.reject(*RANK, *SOURCE, *extra, *SAVE)
        self.reject(*RANK, *SOURCE, *extra, *STREAM, *SAVE)
        for command in ("growth", "duplicates"):
            self.reject(command, *SOURCE, *extra, "--chunk-entries=2", *STREAM, *SAVE)
        self.reject("diff", *SOURCE, "--after-scan=81", "--moves", "--chunk-entries=1",
                    "--label", "empty", *extra, *STREAM, *SAVE)

    def test_wrong_intermediate_digest_even_when_repaired_and_sealed(self):
        # Both delta headers agree, and each body separately passes its own
        # checksum. The middle target is wrong. The endpoint is correct.
        wrong = "9" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=wrong))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=wrong))
        (self.home / "headers").write_bytes(seal.seal_bytes(self.folder))
        self.invalid("--expect-seal", "headers")

    def test_final_target_error_discards_provisional_rows(self):
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, target="a" * 64))
        self.invalid()

    def test_cutoff_honors_prefix_and_rejects_wrong_seal(self):
        (self.home / "early").write_bytes(seal.seal_bytes(self.folder, 7))
        self.invalid("--expect-seal", "early")
        (self.folder / step(81)).write_bytes(b"corrupt suffix\n")
        self.invalid()
        for args in QUERIES:
            with self.subTest(args=args):
                command = [w.CLI, *args, *SOURCE, "--through-scan", "9", "--expect-seal", "early"]
                p = subprocess.run([*command, *STREAM], cwd=self.home, stdin=subprocess.DEVNULL,
                                   capture_output=True, check=True, timeout=12)
                ordinary = subprocess.run(command, cwd=self.home, stdin=subprocess.DEVNULL,
                                          capture_output=True, check=True, timeout=12)
                self.assertEqual((p.stdout, p.stderr), (ordinary.stdout, b""))
                self.assertTrue(p.stdout)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_query_arguments_and_output_directory_guards(self):
        for command in ("inspect", "links", "diff", "growth", "duplicates"):
            for args in (("archive/base.pq", *STREAM), ("archive/base.pq", "--through-scan=0"),
                         ("archive/base.pq", *SOURCE), (*SOURCE, *SOURCE),
                         (*SOURCE, "--step", "archive/" + step(7))):
                self.reject(command, *args, *SAVE)
        for args in (*QUERIES, RANK):
            self.reject(*args, *SOURCE, "--output", "archive/new")
            self.reject(*args, *SOURCE, *STREAM, "--through-scan=0", "--output", "archive/./new")
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, self.files)

    def test_skipped_member_alias_is_protected_during_parse(self):
        alias = self.home / "sink"
        entry = self.folder / step(81)
        os.link(entry, alias)
        with alias.open("ab") as redirected:
            for args in (("inspect", "--filters"), ("links", "--trace"), ("diff", "--moves"),
                         ("duplicates",), ("growth",)):
                result = subprocess.run([w.CLI, *args, *SOURCE, "--through-scan=0", "--invalid"],
                                        cwd=self.home, stdout=subprocess.PIPE, stderr=redirected,
                                        stdin=subprocess.DEVNULL, timeout=10)
                self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertEqual(entry.read_bytes(), self.files[step(81)])

    def test_streamed_descriptor_limit_fails_cleanly_with_ordinary_fallback(self):
        # The second delta replaced the only symlink with a regular file.
        # Include a link in the final state so the trace is observable.
        last = w.update(self.c, puts={w.CHILD: w.link(b"missing-\xfe")})
        (self.home / "late").write_bytes(w.snapshot(last)[0])
        (self.folder / step(82)).write_bytes(w.patch(self.c, last))
        for n in range(83, 110):
            (self.folder / step(n)).write_bytes(w.patch(last, last))
        for args in (("inspect", "--summary"), ("links", "--trace")):
            self.reject(*args, *SOURCE, *STREAM, *SAVE, limits=w.limit_descriptors)
            p = subprocess.run([w.CLI, *args, *SOURCE], cwd=self.home, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=15, preexec_fn=w.limit_descriptors)
            self.assertEqual(p.returncode, 0, p.stderr)
            reference = subprocess.run([w.CLI, *args, "late"], cwd=self.home, capture_output=True,
                                       stdin=subprocess.DEVNULL, timeout=15, check=True)
            self.assertTrue(reference.stdout)
            self.assertEqual(p.stdout, reference.stdout)

    def test_reject_invalid_diff_bounds_and_positional_mixes(self):
        for value in ("", "-1", "1.0", "0x1", "+2", str(1 << 64)):
            self.reject("diff", *SOURCE, "--after-scan=" + value, *SAVE)
        self.reject("diff", *SOURCE, "--after-scan=8", "--through-scan=7", *SAVE)
        self.reject("diff", *SOURCE, "--after-scan=8", "--after-scan=8", *SAVE)
        self.reject("diff", *SOURCE, "--chunk-entries=1", *SAVE)
        self.reject("diff", *SOURCE, "--chunk-entries=1", "--moves")
        for option in ("--after-scan=0", "--through-scan=1", "--stream-steps"):
            self.reject("diff", "archive/base.pq", "archive/base.pq", option, *SAVE)

    def test_recorded_storage_argument_and_destination_guards(self):
        self.reject("growth", *SOURCE, "--after-scan=8", "--through-scan=7", *SAVE)
        self.reject("growth", *SOURCE, "--after-scan=-1", *SAVE)
        self.reject("duplicates", *SOURCE, "--after-scan=0", *SAVE)
        for command in ("growth", "duplicates"):
            self.reject(command, *SOURCE, "--chunk-entries=1")
            self.reject(command, *SOURCE, "--chunk-entries=1", *STREAM, "--output", "archive/saved")
            self.reject(command, *SOURCE, "--label", "unknown", *STREAM, *SAVE)
            self.reject(command, *SOURCE, "--output", "archive/../archive/saved")
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, self.files)

    def test_duplicate_grouping_rechecks_the_skipped_suffix(self):
        def replace():
            old = self.folder / step(81)
            old.rename(self.home / "superseded")
            old.write_bytes(self.files[step(81)])
        self.paused(replace, "duplicates", *SOURCE, "--through-scan=7",
                    "--chunk-entries=2", *STREAM, *SAVE)

    def test_growth_rechecks_prior_steps_even_for_equal_bounds(self):
        self.paused(lambda: (self.folder / step(7)).write_bytes(self.files[step(7)] + b"extra"),
                    "growth", *SOURCE, "--after-scan=81", "--through-scan=81",
                    "--chunk-entries=2", *SAVE)

    def test_replaced_suffix_blocks_batched_recording_comparison(self):
        def replace():
            final = self.folder / step(81)
            final.rename(self.home / "retired")
            final.write_bytes(self.files[step(81)])
        self.paused(replace, "diff", *SOURCE, "--after-scan=3", "--through-scan=7",
                    "--moves", "--chunk-entries=1", *STREAM, *SAVE)

    def test_replaced_prefix_blocks_stdout_even_when_no_paths_match(self):
        def replace():
            first = self.folder / step(7)
            first.rename(self.home / "retired")
            first.write_bytes(self.files[step(7)])
        self.paused(replace, "diff", *SOURCE, "--after-scan=7", "--label", "empty", "--summary")

    def test_replaced_suffix_blocks_ranked_output_at_cutoff(self):
        def replace():
            final = self.folder / step(81)
            final.rename(self.home / "retired")
            final.write_bytes(self.files[step(81)])
        self.paused(replace, *RANK, *SOURCE, *STREAM, "--through-scan=7", *SAVE)

    def test_replaced_directory_blocks_link_trace_on_stdout(self):
        def replace():
            self.folder.rename(self.home / "former")
            self.folder.mkdir()
            for name, data in self.files.items():
                (self.folder / name).write_bytes(data)
        self.paused(replace, "links", *SOURCE, "--trace", *STREAM)

    def test_filter_export_checks_unchanged_recording_before_writing(self):
        self.paused(lambda: (self.folder / step(99)).write_bytes(w.patch(self.c, self.c)),
                    "inspect", *SOURCE, "--filters", *SAVE)


if __name__ == "__main__":
    unittest.main()

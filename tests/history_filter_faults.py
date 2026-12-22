"""History outcome filters must leave validation and private publication intact."""

import unittest

import history_window_faults as window
from history_window_faults import HISTORY, MAX, SAVE, SOURCE, STREAM, step, w


class HistoryFilterFaults(unittest.TestCase):
    setUp = window.HistoryWindowFaults.setUp
    reject = window.HistoryWindowFaults.reject
    success = window.HistoryWindowFaults.success
    paused = window.HistoryWindowFaults.paused

    def test_filter_names_thresholds_and_scope(self):
        for name in ("", "gone", "transient,restored", "moved", "Added", "restored "):
            self.reject(*HISTORY, "--net=" + name, *SAVE)
        for value in ("0", "", "0x1", "+3", "-2", "1.0", str(MAX + 1)):
            self.reject(*HISTORY, "--min-changes=" + value, *SAVE)
        self.reject(*HISTORY, "--min-changes=2", "--min-changes", "2", *SAVE)
        for command in ("inspect", "replay", "verify", "links", "squash", "seal"):
            self.reject(command, *SOURCE, "--net", "transient", *SAVE)
            self.reject(command, *SOURCE, "--min-changes=1", *SAVE)
        self.reject("diff", "archive/base.pq", "archive/base.pq", "--net=modified")
        self.assertEqual(self.success("--min-changes", str(MAX), "--check"), [])
        self.assertEqual(self.success("--by-step", "--min-changes=01"),
                         self.success("--by-step"))

    def test_transition_mode_is_exclusive_and_events_require_detail(self):
        for option in ("--transitions", "--summary", "--by-step", "--event=moved",
                       "--moves", "--event=unknown", "--transitions=yes"):
            self.reject(*HISTORY, "--transitions", option, *SAVE)
        for option in ("--event=removed", "--ignore-mode"):
            self.reject(*HISTORY, option, *SAVE)
            self.reject(*HISTORY, option, "--by-step", *SAVE)
            self.reject(*HISTORY, "--summary", option, *SAVE)
        for command in ("verify", "replay", "diff", "inspect", "links", "duplicates", "growth"):
            self.reject(command, *SOURCE, "--transitions", *SAVE)
        # Flag order never changes which comparisons qualify.
        opts = ("--event", "removed", "--ignore-mode", "--check")
        expected = self.success("--transitions", *opts, status=1)
        self.assertTrue(expected)
        self.assertEqual(self.success(*opts, "--transitions", status=1), expected)

    def test_changed_prefix_blocks_transition_publication_even_after_a_cutoff(self):
        self.paused(lambda: (self.folder / step(7)).write_bytes(self.files[step(7)] + b"extra"),
                    *HISTORY, "--after-scan=7", "--transitions", *STREAM, *SAVE)

    def test_unmatched_paths_cannot_hide_an_invalid_intermediate_digest(self):
        wrong = "e" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=wrong))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=wrong))
        args = (*HISTORY, "--net", "restored", f"--min-changes={MAX}", "--check")
        self.reject(*args)
        self.reject(*args, "--transitions")
        for mode in ((), STREAM):
            self.reject(*args, "--transitions", "--event=modified", *mode, *SAVE)
            self.reject(*args, "--summary", *mode)
            self.reject(*args, "--by-step", *mode, *SAVE)
            self.reject(*args, *mode, *SAVE)

    def test_only_matching_lifetimes_contribute_to_step_overflow(self):
        large = {("alpha", f"tree/payload-{i}".encode()): dict(w.file(b"big"), size=2**63 - 1)
                 for i in range(3)}
        # Three large additions exceed uint64 together. Only the small
        # removal matches the selected net outcome.
        b = w.update(self.a, puts=large)
        c = w.update(b, w.RAW)
        (self.folder / step(7)).write_bytes(w.patch(self.a, b))
        (self.folder / step(81)).write_bytes(w.patch(b, c))
        for mode in ((), STREAM):
            self.reject(*HISTORY, "--by-step", "--net=added", *mode, *SAVE)
            rows = self.success("--by-step", *mode, "--net", "removed", "--check", status=1)
            self.assertEqual([r["changes"] for r in rows], [0, 0, 0, 1, 0, 0])
            self.assertEqual([r["bytes_delta"] for r in rows], [0, 0, 0, -5, 0, 0])
            rows = self.success("--by-step", *mode, "--min-changes=2", "--check")
            self.assertEqual([r["changes"] for r in rows], [0] * 6)

    def test_empty_match_still_requires_stable_inputs(self):
        def replace():
            member = self.folder / step(81)
            member.rename(self.home / "replaced")
            member.write_bytes(self.files[step(81)])
        self.paused(replace, *HISTORY, "--net=added", f"--min-changes={MAX}", *STREAM, *SAVE)


if __name__ == "__main__":
    unittest.main()

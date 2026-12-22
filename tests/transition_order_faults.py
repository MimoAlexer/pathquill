"""Seals, usage constraints and publication timing in chronological history."""

import unittest

import history_window_faults as window
from history_window_faults import HISTORY, SAVE, SOURCE, STREAM, step, w

CHRONO = ("--transitions", "--order=step")
SORT = ("--chunk-entries=1", *SAVE)


class TransitionOrderFaults(unittest.TestCase):
    setUp = window.HistoryWindowFaults.setUp
    reject = window.HistoryWindowFaults.reject
    paused = window.HistoryWindowFaults.paused
    success = window.HistoryWindowFaults.success

    def test_order_needs_a_single_transition_view(self):
        for value in ("", "Step", "event", "path,step", "asc", "root"):
            self.reject(*HISTORY, "--transitions", "--order=" + value, *SAVE)
        for order in ("path", "step"):
            self.reject(*HISTORY, *CHRONO, "--order", order, *SAVE)
            for mode in ((), ("--summary",), ("--by-step",), ("--most-changed=2",)):
                self.reject(*HISTORY, *mode, "--order", order, *SAVE)
            for command in ("diff", "growth", "verify", "replay", "duplicates", "inspect"):
                self.reject(command, *SOURCE, "--order", order, *SAVE)
        self.assertEqual(self.success(*CHRONO), self.success("--order", "step", "--transitions"))

    def test_a_matching_seal_is_required_before_publication(self):
        (self.home / "short").write_bytes(window.seal.seal_bytes(self.folder, 7))
        self.reject(*HISTORY, *CHRONO, "--expect-seal=short", "--after-scan=7", *STREAM, *SORT)
        rows = self.success(*CHRONO, "--expect-seal=short", "--through-scan=7", "--check", status=1)
        self.assertEqual([(r["step"], r["scan"]) for r in rows], [(1, 7), (1, 7)])

    def test_empty_filter_still_checks_hidden_states(self):
        wrong = "1" * 64
        (self.folder / step(7)).write_bytes(w.patch(self.a, self.b, target=wrong))
        (self.folder / step(81)).write_bytes(w.patch(self.b, self.c, base=wrong))
        flags = (*HISTORY, *CHRONO, "--after-scan=7", "--label=empty", "--check")
        self.reject(*flags)
        for mode in ((), STREAM):
            self.reject(*flags, *mode, *SAVE)
            self.reject(*flags, *mode, *SORT)

    def test_changing_inputs_or_aliases_block_publication(self):
        self.reject(*HISTORY, *CHRONO, "--chunk-entries=1", "--output", "archive/other")
        self.paused(lambda: (self.folder / step(81)).write_bytes(self.files[step(81)] + b"\n"),
                    *HISTORY, *CHRONO, *STREAM, *SORT)


if __name__ == "__main__":
    unittest.main()

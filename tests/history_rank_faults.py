"""Publication and byte limits around ranked history reports."""

import json
import subprocess
import unittest

import history_window_faults as window
from history_window_faults import HISTORY, SAVE, SOURCE, STREAM, step, w


class HistoryRankFaults(unittest.TestCase):
    setUp = window.HistoryWindowFaults.setUp
    reject = window.HistoryWindowFaults.reject
    success = window.HistoryWindowFaults.success
    paused = window.HistoryWindowFaults.paused

    def test_scope_duplicates_and_selections(self):
        for option in ("--most-changed", "--most-changed=", "--most-changed=+1",
                       "--most-changed=0x1", "--most-changed=18446744073709551616"):
            self.reject(*HISTORY, option)
        for mode in ("--most-changed=1", "--event=removed", "--ignore-mode"):
            self.reject(*HISTORY, "--most-changed", "2", mode, *SAVE)
        for command in ("verify", "inspect", "links", "squash", "replay", "duplicates", "growth", "diff"):
            self.reject(command, *SOURCE, "--most-changed", "1", *SAVE)
        self.reject("history", "archive/base.pq", "archive/base.pq", *STREAM, "--most-changed=1")
        self.reject(*HISTORY, "--most-changed=2", "--chunk-entries=1", "--output", "archive/forbidden")
        self.assertEqual(self.success("--most-changed=0002", *STREAM, "--check", status=1),
                         self.success("--most-changed=2"))
        self.assertEqual(self.success("--most-changed=1", *STREAM, "--label=empty", "--check"), [])

    def test_corrupt_tail_cannot_release_top_result(self):
        member = self.folder / step(81)
        member.write_bytes(self.files[step(81)] + b"\n")
        for mode in ((), STREAM):
            for arguments in ((), ("--label=empty",), ("--net=restored",)):
                opts = (*HISTORY, "--most-changed=1", "--check", *arguments, *mode)
                self.reject(*opts)
                self.reject(*opts, *SAVE)
                self.reject(*opts, "--chunk-entries=1", *SAVE)

    def test_replaced_setup_step_blocks_stdout(self):
        self.paused(lambda: (self.folder / step(7)).write_bytes(self.files[step(7)] + b"\n"),
                    *HISTORY, "--after-scan=7", *STREAM, "--most-changed=1")

    def test_changed_session_blocks_private_sort(self):
        self.paused(lambda: (self.folder / "late").write_bytes(b"unexpected"),
                    *HISTORY, *STREAM, "--most-changed=1", "--chunk-entries=1", *SAVE)

    def test_two_large_endpoints_share_a_row_across_private_run_merges(self):
        # Each canonical input row fits the 2 MiB ceiling. Their combined
        # output row exceeds it, even without the private sorting prefix.
        def observation(target):
            return w.update(self.a, puts={w.CHILD: dict(kind="symlink", mode="0777", target=target)})

        a, b = observation("a" * 1_120_000), observation("b" * 1_120_000)
        c = w.update(b, w.RAW, puts={w.FRESH: w.file(b"new")})
        (self.folder / "base.pq").write_bytes(w.snapshot(a)[0])
        (self.folder / step(7)).write_bytes(w.patch(a, b))
        (self.folder / step(81)).write_bytes(w.patch(b, c))
        flags = (*HISTORY, "--most-changed=3", "--check", *STREAM)

        def generate(*extra):
            p = subprocess.run([w.CLI, *flags, *extra], cwd=self.home, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=25)
            self.assertEqual((p.returncode, p.stderr), (1, b""))
            return p.stdout

        expected = generate()
        large, = [line for line in expected.splitlines() if len(line) > 2 * 1024 * 1024]
        row = json.loads(large)
        self.assertEqual((row["before"], row["after"]), (a[w.CHILD], b[w.CHILD]))
        self.assertEqual(generate("--chunk-entries=1", *SAVE), b"")
        self.assertEqual((self.out / "saved").read_bytes(), expected)

    def test_input_line_limit_still_applies(self):
        a = w.update(self.a, puts={w.CHILD: dict(kind="symlink", mode="0777", target="x" * 2_097_152)})
        (self.folder / "base.pq").write_bytes(w.snapshot(a)[0])
        (self.folder / step(7)).write_bytes(w.patch(a, self.b))
        self.reject(*HISTORY, "--most-changed=1", "--chunk-entries=1", *STREAM, *SAVE)


if __name__ == "__main__":
    unittest.main()

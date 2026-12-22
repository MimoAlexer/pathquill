"""Append-mode regression cases for saved destinations and parser diagnostics."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOT = "--root=src=tree"
WATCH = ("watch", ROOT, "--from", "before", "--scans", "1", "--debounce-ms", "0")


class DestinationDiagnostics(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-dest-diagnostics-")
        self.addCleanup(box.cleanup)
        self.work = Path(box.name)
        (self.work / "tree").mkdir()
        self.append("tree/item", b"first")
        self.append("before", self.cli(("snapshot", ROOT)).stdout)
        self.append("tree/item", b" plus edit")
        self.append("after", self.cli(("snapshot", ROOT)).stdout)
        self.append("step", self.cli(("delta", "before", "after")).stdout)
        self.append("policy", self.cli(("inspect", "before", "--filters")).stdout)
        self.append("keep", b"original destination\n\x00\xff")
        self.append("--flag-like", b"flag-like destination\n")
        self.append("unrelated.log", b"earlier diagnostic\n")
        self.protected = {}
        for name in ("before", "after", "step", "policy", "keep", "--flag-like"):
            path = self.work / name
            os.link(path, self.work / ("alias-" + name))
            self.protected[name] = path.read_bytes()

    def append(self, name, data):
        with (self.work / name).open("ab") as sink:
            sink.write(data)

    def cli(self, args, status=0, stderr=subprocess.PIPE):
        proc = subprocess.run([CLI, *args], cwd=self.work, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=stderr, timeout=8)
        self.assertEqual(proc.returncode, status, (args, proc.stdout[:300], proc.stderr))
        if status == 2:
            self.assertEqual(proc.stdout, b"", args)
        return proc

    def intact(self):
        for name, data in self.protected.items():
            path = self.work / name
            self.assertTrue(path.samefile(self.work / ("alias-" + name)), name)
            self.assertEqual(path.read_bytes(), data, name)
        self.assertFalse((self.work / "new").exists())
        self.assertFalse(list(self.work.glob(".pathquill-*.tmp")))

    def collision(self, name, args):
        # Existing stderr is append-only. Any metric, readiness line or
        # diagnostic is therefore visible as a byte-for-byte mismatch.
        for sink_name in (name, "alias-" + name):
            with self.subTest(args=args, stderr=sink_name):
                with (self.work / sink_name).open("ab") as sink:
                    self.cli(args, status=2, stderr=sink)
                self.intact()

    def test_all_existing_destinations_before_stats_or_diagnostics(self):
        for args in (
            ("snapshot", ROOT, "--output", "keep"),
            ("snapshot", ROOT, "--output=keep", "--stats"),
            ("inspect", "before", "--filters", "--output", "keep"),
            ("delta", "before", "after", "--output=keep"),
            ("diff", "before", "after", "--output", "keep"),
            ("replay", "before", "step", "--output", "keep"),
            ("squash", "before", "step", "--output=keep"),
            ("check", "before", ROOT, "--checkpoint", "keep", "--stats"),
            ("check", "before", ROOT, "--delta-output=keep", "--stats"),
            (*WATCH, "--checkpoint=keep", "--stats"),
            (*WATCH, "--delta-output", "keep"),
        ):
            self.collision("keep", args)
        self.collision("--flag-like", ("snapshot", ROOT, "--output=--flag-like", "--stats"))

    def test_destination_protected_before_earlier_operational_error(self):
        for args in (
            ("snapshot", "--root=src=missing", "--output", "keep"),
            ("snapshot", ROOT, "--filters-from=missing", "--output=keep"),
            ("delta", "missing", "after", "--output", "keep"),
            ("check", "missing", ROOT, "--checkpoint=keep"),
            ("watch", ROOT, "--from=missing", "--scans=1", "--delta-output=keep"),
        ):
            self.collision("keep", args)

    def test_already_recognized_paths_survive_later_parse_failures(self):
        for name, args in (
            ("before", ("verify", "before", "--invalid")),
            ("after", ("diff", "before", "after", "--label=")),
            ("after", ("history", "before", "after", "--only")),
            ("step", ("history", "before", "--step", "step", "--label=")),
            ("step", ("replay", "before", "step", "--output=")),
            ("before", ("watch", ROOT, "--from=before", "--scans=0")),
            ("step", ("watch", ROOT, "--from=before", "--step=step", "--scans=0")),
            ("step", ("check", "before", ROOT, "--step", "step", "--jobs=0")),
            ("policy", ("snapshot", ROOT, "--filters-from", "policy", "--jobs=0")),
            ("policy", ("explain", "--filters-from=policy", "candidate", "--invalid")),
            ("before", ("check", "before", ROOT, "--checkpoint", "new", "--event=bad")),
            ("keep", ("snapshot", ROOT, "--output=keep", "--jobs=0")),
            ("keep", ("snapshot", ROOT, "--output", "keep", "--output", "new")),
            ("keep", ("check", "before", ROOT, "--checkpoint=keep", "--delta-output=new")),
            ("keep", (*WATCH, "--delta-output=keep", "--bad-watch-option")),
        ):
            self.collision(name, args)

    def test_real_errors_still_reach_an_unrelated_append_log(self):
        log = self.work / "unrelated.log"
        (self.work / "symbol").symlink_to("keep")
        for args in (
            ("verify", "before", "--invalid"),
            ("snapshot", ROOT, "--output", "keep"),
            ("check", "before", ROOT, "--stats", "--delta-output=keep"),
            (*WATCH, "--checkpoint=keep"),
        ):
            with self.subTest(args=args):
                offset = log.stat().st_size
                with log.open("ab") as sink:
                    self.cli(args, status=2, stderr=sink)
                self.assertIn(b"pathquill:", log.read_bytes()[offset:])
                self.assertTrue((self.work / "symbol").is_symlink())
                self.intact()

    def test_symbolic_paths_never_require_opening_the_link_target(self):
        (self.work / "symbol").symlink_to("keep")
        for args in [("snapshot", ROOT, "--output", "symbol", "--stats"),
                     ("verify", "symbol")]:
            self.collision("keep", args)
            # A normal pipe remains able to show the name and the failure.
            self.assertIn(b"pathquill:", self.cli(args, status=2).stderr)

    def test_explain_candidates_are_hypothetical_even_when_stderr_names_them(self):
        log = self.work / "unrelated.log"
        os.link(log, self.work / "alias.log")
        # Only the profile is a saved input. Both candidate strings happen
        # to name the very inode receiving stderr, which must be harmless.
        args = ("explain", "--filters-from", "policy", "--", "alias.log", "unrelated.log")
        with log.open("ab") as sink:
            proc = self.cli(args, stderr=sink)
        self.assertEqual([json.loads(row)["path"] for row in proc.stdout.split(b"\n")[:-1]],
                         ["alias.log", "unrelated.log"])
        self.assertEqual(log.read_bytes(), b"earlier diagnostic\n")
        # An actual command error must still be reported to this log.
        with log.open("ab") as sink:
            self.cli(("explain", "alias.log", "--invalid"), status=2, stderr=sink)
        self.assertIn(b"pathquill:", log.read_bytes())
        self.intact()


if __name__ == "__main__":
    unittest.main()

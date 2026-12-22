"""Live resource limits. Run python3 tests/scan_limits.py ./pathquill -v."""

import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
ROOTS = ("--root", "Z=last", "--root", "A=first")
FILTERS = ("--include", "data/**", "--include", "**/*.picked", "--exclude", "data/private")
PROFILE = ("--filters-from", "policy.json")
FLAGS = ("--limit-entries", "--limit-bytes", "--limit-file-bytes")
MAX = 2**64 - 1
TOTALS = (9, 22, 9)


def limits(entries, total, largest):
    return tuple(f"{flag}={value}" for flag, value in zip(FLAGS, (entries, total, largest)))


def populate(home):
    a, z = home / "first/data", home / "last/data"
    a.mkdir(parents=True)
    z.mkdir(parents=True)
    (a / "note").write_bytes(b"12345")
    os.link(a / "note", a / os.fsdecode(b"other-\xff"))
    (a / "empty").touch()
    (a / "link").symlink_to("missing-" + "x" * 100)
    os.mkfifo(a / "fifo")
    (z / "end").write_bytes(b"123456789")
    (z / "private").mkdir()
    (z / "private/ignored.picked").write_bytes(b"x" * 1000)
    (a.parent / "unselected").write_bytes(b"y" * 1000)
    # This unselected parent must be traversed to reach one selected path.
    (z.parent / "nested").mkdir()
    (z.parent / "nested/leaf.picked").write_bytes(b"abc")
    (z.parent / "nested/other").write_bytes(b"z" * 1000)
    profile = dict(schema="pathquill.filters.v1", include=["data/**", "**/*.picked"],
                   exclude=["data/private"])
    (home / "policy.json").write_text(json.dumps(profile), encoding="utf-8")
    return z / "end"


class ScanLimits(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-limits-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.end = populate(self.home)
        self.saved = self.home / "baseline"
        self.initial = self.cli("snapshot", *ROOTS, *FILTERS).stdout
        self.saved.write_bytes(self.initial)
        self.addCleanup(self.check_baseline)

    def check_baseline(self):
        self.assertEqual(self.saved.read_bytes(), self.initial)

    def cli(self, *args, status=0):
        p = subprocess.run([CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        self.assertEqual(p.returncode, status, (args, p.stderr[:512]))
        return p

    def failed(self, *args):
        names = set(self.home.iterdir())
        p = self.cli(*args, status=2)
        self.assertEqual(p.stdout, b"", args)
        self.assertTrue(p.stderr, args)
        self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        self.assertNotIn(b"pathquill: ready", p.stderr)
        self.assertEqual(set(self.home.iterdir()), names)
        self.check_baseline()

    def metric(self, line, number, cached=False):
        row = json.loads(line)
        self.assertEqual((row["schema"], row["scan"]), ("pathquill.scan.v1", number))
        self.assertEqual((row["roots"], row["entries"], row["files"]), (2, 9, 5))
        self.assertEqual((row["hashed_files"], row["cache_hits"], row["bytes_hashed"]),
                         (0, 5, 0) if cached else (5, 0, 22))

    def test_exact_multi_root_limits_are_local_to_each_scan(self):
        exact = limits(*TOTALS)
        for flags in (exact, limits(MAX, MAX, MAX)):
            p = self.cli("snapshot", *ROOTS, *PROFILE, *flags, "--stats", "--jobs", "4")
            self.assertEqual(p.stdout, self.initial)
            self.metric(p.stderr, 1)
        # A limited capture has the same header, filters and body as an unlimited one.
        p = self.cli("snapshot", *ROOTS, *FILTERS, *exact, "--output", "bounded")
        self.assertEqual(p.stdout, b"")
        self.assertEqual((self.home / "bounded").read_bytes(), self.initial)
        p = self.cli("watch", *ROOTS, *PROFILE, *exact, "--jobs", "3", "--hash-cache",
                     "--rehash-every", "2", "--interval-ms", "3", "--scans", "4",
                     "--stats", "--checkpoint", "settled")
        self.assertEqual(p.stdout, b"")
        stats = p.stderr.splitlines()
        self.assertEqual(len(stats), 4)
        for i, line in enumerate(stats, 1):
            self.metric(line, i, cached=i % 2 == 0)
        self.assertEqual((self.home / "settled").read_bytes(), self.initial)

    def test_zero_is_a_real_limit(self):
        none = (*ROOTS, "--include", "missing")
        empty = self.cli("snapshot", *none, *limits(0, 0, 0))
        self.assertEqual(json.loads(empty.stdout)["entries"], 0)
        # Two directory rows, one empty regular file, a long link and a FIFO.
        selected = (*ROOTS, "--include", "data", "--include", "data/empty",
                    "--include", "data/link", "--include", "data/fifo")
        p = self.cli("snapshot", *selected, *limits(5, 0, 0), "--stats")
        self.assertEqual(json.loads(p.stderr)["entries"], 5)
        self.assertEqual(json.loads(p.stderr)["bytes_hashed"], 0)
        self.failed("snapshot", *selected, *limits(4, 0, 0), "--stats")
        for flag in FLAGS:
            self.failed("snapshot", *ROOTS, *FILTERS, flag, "0", "--stats")

    def test_startup_failure_is_silent_and_cannot_publish(self):
        self.end.write_bytes(b"different")
        for index, flag in enumerate(FLAGS):
            values = list(TOTALS)
            values[index] -= 1
            for cmd in [
                ("snapshot", *PROFILE),
                ("snapshot", *FILTERS, "--output", "snapshot"),
                ("check", "baseline", "--label", "A", "--summary", "--checkpoint", "next"),
                ("check", "baseline", "--only", "data/empty", "--delta-output", "delta"),
                ("watch", *PROFILE, "--scans", "1", "--checkpoint", "fresh"),
                ("watch", "--from", "baseline", "--hash-cache", "--debounce-ms", "0",
                 "--scans", "1", "--checkpoint", "resumed"),
            ]:
                with self.subTest(flag=flag, command=cmd):
                    self.failed(*cmd, *ROOTS, *limits(*values), "--stats", "--jobs", "4")
        self.failed("watch", *ROOTS, *FILTERS, "--limit-bytes", "21", "--scans", "1")

    def test_report_selection_does_not_narrow_capture(self):
        self.end.write_bytes(b"different")
        current = self.cli("snapshot", *ROOTS, *FILTERS).stdout
        self.assertNotEqual(current, self.initial)
        args = ("check", "baseline", *ROOTS, "--label", "A", "--only", "data/empty",
                *limits(*TOTALS), "--jobs", "3", "--stats")
        for flag, target in (("--checkpoint", "next"), ("--delta-output", "patch")):
            p = self.cli(*args, flag, target)
            self.assertEqual(p.stdout, b"")
            self.metric(p.stderr, 1)
        self.assertEqual((self.home / "next").read_bytes(), current)
        self.assertEqual(self.cli("replay", "baseline", "patch").stdout, current)

    def test_saved_entries_do_not_consume_live_limits(self):
        self.end.unlink()
        current = self.cli("snapshot", *ROOTS, *FILTERS).stdout
        for before, after, status in [
            (("check", "baseline"), "checked", 1),
            (("watch", "--from", "baseline", "--debounce-ms", "0", "--scans", "1"), "resumed", 0),
        ]:
            p = self.cli(*before, *ROOTS, *limits(8, 13, 5), "--checkpoint", after, status=status)
            event = json.loads(p.stdout)
            self.assertEqual((event["root"], event["path"], event["event"]),
                             ("Z", "data/end", "removed"))
            self.assertEqual((self.home / after).read_bytes(), current)

    def test_growth_after_a_cached_poll_stops_without_advancing(self):
        # Only the indicated limit will fail. For the byte cap, a new ten-byte
        # hash alone fits easily. The thirteen cached bytes put it over budget.
        for flag, cap, resumed in [(FLAGS[0], 9, False), (FLAGS[1], 22, True), (FLAGS[2], 9, True)]:
            with self.subTest(flag=flag):
                self.end.write_bytes(b"different")
                added = self.end.parent / "new"
                origin = ("--from", "baseline") if resumed else FILTERS
                args = ("watch", *ROOTS, *origin, "--hash-cache", "--jobs", "3", "--stats",
                        "--scans", "3", "--interval-ms", "250", "--debounce-ms", "0",
                        flag, str(cap), "--checkpoint", "last-good")
                names = set(self.home.iterdir())
                with subprocess.Popen([CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as p:
                    try:
                        for scan in (1, 2):
                            self.assertTrue(select.select([p.stderr], [], [], 5)[0], "missing scan")
                            self.metric(p.stderr.readline(), scan, cached=scan == 2)
                        if flag == FLAGS[0]:
                            added.touch()
                        else:
                            self.end.write_bytes(b"0123456789")
                        out, err = p.communicate(timeout=8)
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.wait()
                        added.unlink(missing_ok=True)
                self.assertEqual(p.returncode, 2, (out, err))
                self.assertTrue(err)
                self.assertNotIn(b"pathquill.scan.v1", err)
                if resumed:
                    event = json.loads(out)
                    self.assertEqual((event["scan"], event["event"], event["path"]),
                                     (1, "modified", "data/end"))
                else:
                    self.assertEqual(out, b"")
                self.assertEqual(set(self.home.iterdir()), names)
                self.check_baseline()

    def test_strict_unsigned_arguments_and_command_scope(self):
        for flag in FLAGS:
            for value in ("", "-1", "+1", " 9", "9 ", "0x20", "10.5", "10x", str(MAX + 1)):
                with self.subTest(flag=flag, value=value):
                    self.failed("snapshot", *ROOTS, *FILTERS, f"{flag}={value}", "--stats")
            for cmd in [("snapshot", *FILTERS), ("check", "baseline"),
                        ("watch", *FILTERS, "--scans", "1")]:
                self.failed(*cmd, *ROOTS, "--stats", flag)
                self.failed(*cmd, *ROOTS, "--stats", flag, "100", f"{flag}=100")
            for cmd in (("inspect", "baseline"), ("verify", "baseline"),
                        ("diff", "baseline", "baseline"), ("delta", "baseline", "baseline")):
                self.failed(*cmd, flag, "100")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main()

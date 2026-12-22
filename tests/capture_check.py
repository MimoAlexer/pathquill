"""Black-box check captures. Run with python3 tests/capture_check.py ./pathquill."""

import json
import os
from pathlib import Path
import resource
import select
import stat
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
FLAGS = ("--checkpoint", "--delta-output")
ROOTS = ("--root", "Z=z", "--root", "A=a")
FILTERS = ("--include", "**/*.txt", "--exclude", "excluded")
RAW_OLD = b"src/old-\x80.txt"
RAW_NEW = b"src/new-\xff.txt"


def records(raw):
    if raw and not raw.endswith(b"\n"):
        raise AssertionError("unterminated NDJSON")
    return [json.loads(line.decode()) for line in raw.split(b"\n")[:-1]]


class CaptureCheck(unittest.TestCase):
    def cli(self, *args, status=0, **options):
        p = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10, **options)
        self.assertEqual(p.returncode, status, (args, p.stderr, p.stdout[:160]))
        if status == 2:
            self.assertTrue(p.stderr, args)
        return p

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-capture-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "reports"
        self.out.mkdir()
        self.a, self.z = self.base / "a", self.base / "z"
        for tree in (self.a, self.z):
            (tree / "src/hidden").mkdir(parents=True)
            (tree / "excluded").mkdir()
            (tree / "excluded/ignored.txt").write_bytes(b"ignored")
            (tree / "src/skip.bin").write_bytes(b"unselected")
        self.selected = self.a / "src/changed.txt"
        self.unreported = self.z / "src/changed.txt"
        self.selected.write_bytes(b"old")
        self.unreported.write_bytes(b"before")
        (self.a / "src/stable.txt").write_bytes(b"stable")
        (self.a / "src/hidden/item.txt").write_bytes(b"original")
        (self.a / os.fsdecode(RAW_OLD)).write_bytes(b"unique move")
        (self.z / "src/remove.txt").write_bytes(b"gone")
        self.before = self.cli("snapshot", *ROOTS, *FILTERS).stdout
        (self.base / "before").write_bytes(self.before)

        self.selected.write_bytes(b"new")
        self.unreported.write_bytes(b"after")
        (self.a / "src/hidden/item.txt").write_bytes(b"review")
        (self.a / os.fsdecode(RAW_OLD)).rename(self.a / os.fsdecode(RAW_NEW))
        (self.z / "src/remove.txt").unlink()
        os.symlink(b"missing-\xfe", os.fsencode(self.z / "src/link.txt"))
        (self.z / "excluded/ignored.txt").write_bytes(b"ignored edit")
        (self.z / "src/skip.bin").write_bytes(b"unselected edit")
        self.current = self.cli("snapshot", *ROOTS, *FILTERS).stdout
        (self.base / "current").write_bytes(self.current)
        self.delta = self.cli("delta", "before", "current").stdout
        (self.base / "reference.delta").write_bytes(self.delta)
        self.check = ("check", "before", *ROOTS)
        self.assertIn(RAW_NEW.hex().encode(), self.current)
        self.assertIn(b"missing-\xfe".hex().encode(), self.current)
        self.assertNotIn(b"ignored.txt", self.current)
        self.assertNotIn(b"skip.bin", self.current)

    def assert_stats(self, stderr):
        metric, = records(stderr)
        entries = records(self.current)[1:]
        sizes = [row["size"] for row in entries if row["kind"] == "file"]
        self.assertEqual((metric["schema"], metric["scan"]), ("pathquill.scan.v1", 1))
        self.assertEqual((metric["roots"], metric["entries"]), (2, len(entries)))
        self.assertEqual((metric["files"], metric["hashed_files"], metric["bytes_hashed"]),
                         (len(sizes), len(sizes), sum(sizes)))

    def assert_capture(self, flag, path, baseline="before"):
        info = path.lstat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        if flag == "--checkpoint":
            self.assertEqual(path.read_bytes(), self.current)
            self.cli("verify", path)
        else:
            expected = self.delta if baseline == "before" else self.cli("delta", baseline, "current").stdout
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(self.cli("replay", baseline, path).stdout, self.current)
        self.assertEqual((self.base / "before").read_bytes(), self.before)
        self.assertEqual((self.base / "current").read_bytes(), self.current)

    def test_report_selection_never_narrows_capture(self):
        narrow = ("--label", "A", "--only", "src/**", "--omit", "src/hidden", "--moves")
        cases = [
            ((), 1), (narrow, 1), ((*narrow, "--summary"), 1),
            (("--only", "**/stable.txt"), 0), (("--label", "A", "--omit", "src", "--summary"), 0),
        ]
        for i, (selection, status) in enumerate(cases):
            reference = self.cli("diff", "--check", "before", "current", *selection,
                                 status=status).stdout
            if selection == narrow:
                moved, = [r for r in records(reference) if r["event"] == "moved"]
                self.assertEqual((moved["from_path_hex"], moved["path_hex"]),
                                 (RAW_OLD.hex(), RAW_NEW.hex()))
            for flag in FLAGS:
                with self.subTest(flag=flag, selection=selection):
                    target = self.out / f"{i}{flag}"
                    p = self.cli(*self.check, *selection, "--stats", "--jobs", "3",
                                 flag, target, status=status, umask=0)
                    self.assertEqual(p.stdout, reference)
                    self.assert_stats(p.stderr)
                    self.assert_capture(flag, target)
        self.assertEqual(len(list(self.out.iterdir())), len(cases) * len(FLAGS))

    def test_unchanged_capture_and_repeated_checks(self):
        for flag in FLAGS:
            for n in range(2):
                target = self.out / f"baseline {n}{flag}"
                p = self.cli("check", "current", *ROOTS, "--stats", f"{flag}={target}")
                self.assertEqual(p.stdout, b"")
                self.assert_stats(p.stderr)
                self.assert_capture(flag, target, baseline="current")
                if flag == "--delta-output":
                    header, = records(target.read_bytes())
                    self.assertEqual(header["changes"], 0)
                saved = target.read_bytes()
                self.cli(*self.check, flag, target, status=2)
                self.assertEqual(target.read_bytes(), saved)

    def test_the_report_and_capture_use_one_observation(self):
        selection = ("--label", "A", "--only", "src/changed.txt")
        reference = self.cli("diff", "before", "current", *selection).stdout
        self.assertTrue(0 < len(reference) < 4096)
        for flag in FLAGS:
            self.selected.write_bytes(b"new")
            self.unreported.write_bytes(b"after")
            target = self.out / flag
            read_fd, write_fd = os.pipe()
            # Fill the output pipe before launch. The scan-complete metrics line
            # lets us change the fixture while the report cannot be flushed.
            with os.fdopen(read_fd, "rb", buffering=0) as reader, \
                 os.fdopen(write_fd, "wb", buffering=0) as writer:
                os.set_blocking(write_fd, False)
                padding = 0
                try:
                    while True:
                        padding += os.write(write_fd, b"." * 4096)
                except BlockingIOError:
                    os.set_blocking(write_fd, True)
                self.assertGreaterEqual(padding, 4096)
                p = subprocess.Popen([CLI, *self.check, *selection, flag, target, "--stats"],
                                     cwd=self.base, stdin=subprocess.DEVNULL, bufsize=0,
                                     stdout=writer, stderr=subprocess.PIPE)
                writer.close()
                try:
                    self.assertTrue(select.select([p.stderr], [], [], 5)[0], "no scan metrics")
                    metric = p.stderr.readline()
                    self.assert_stats(metric)
                    self.assertFalse(target.exists(), "capture published before report flush")
                    self.selected.write_bytes(b"late selected edit")
                    self.unreported.write_bytes(b"late hidden edit")
                    while padding:
                        chunk = reader.read(min(padding, 16384))
                        self.assertTrue(chunk)
                        self.assertEqual(chunk, b"." * len(chunk))
                        padding -= len(chunk)
                    _, extra = p.communicate(timeout=8)
                    self.assertEqual((p.returncode, extra), (1, b""))
                    self.assertEqual(reader.read(), reference)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait()
                    p.stderr.close()
            self.assert_capture(flag, target)

    def footprint(self):
        # Check only generated fixtures, including hidden staging names. Never
        # dereference links even if the failed command involved a link target.
        folders = [self.base, self.out]
        for tree in (self.a, self.z):
            folders.extend((tree, tree / "src", tree / "src/hidden", tree / "excluded"))
        result = {}
        for folder in folders:
            for path in folder.iterdir():
                st = path.lstat()
                content = path.read_bytes() if stat.S_ISREG(st.st_mode) else None
                if stat.S_ISLNK(st.st_mode):
                    content = os.readlink(path)
                result[path] = (st.st_ino, st.st_mode, content)
        return result

    def test_rejects_invalid_selection_scan_and_destination(self):
        (self.out / "existing").write_bytes(b"keep")
        (self.out / "link").symlink_to("existing")
        (self.out / "dangling").symlink_to("absent")
        (self.base / "alias").symlink_to("reports")
        (self.base / "bad").write_bytes(self.before[:-1])
        expected = self.footprint()
        for flag in FLAGS:
            target = self.out / "never"
            invalid = [
                (*self.check, "--label", "unknown", flag, target),
                (*self.check, "--only", "a/**b", flag, target),
                (*self.check, "--omit", "/root", flag, target),
                ("check", "bad", *ROOTS, flag, target),
                ("check", "before", "--root", "A=a", "--root", "Z=missing", flag, target),
                ("check", "before", "--root", "A=a", flag, target),
            ]
            for path in ("before", "reports", "reports/existing", "reports/link",
                         "reports/dangling", "alias/new", "a/new", "z/excluded/new",
                         "reports/../z/src/unselected.bin", "z/src/changed.txt"):
                invalid.append((*self.check, "--label", "A", flag, path))
            for args in invalid:
                with self.subTest(args=args):
                    self.cli(*args, status=2)
                    self.assertEqual(self.footprint(), expected)

    def test_conflicts_duplicates_and_command_scope(self):
        expected = self.footprint()
        for flag in FLAGS:
            other = FLAGS[1 - FLAGS.index(flag)]
            destination = self.out / "never"
            cases = [
                (*self.check, flag, destination, other, "also-never"),
                (*self.check, flag, destination, flag, "also-never"),
                (*self.check, flag), (*self.check, flag + "="),
                ("snapshot", *ROOTS, flag, destination),
                ("diff", "before", "current", flag, destination),
                ("delta", "before", "current", flag, destination),
                ("replay", "before", "reference.delta", flag, destination),
            ]
            if flag == "--delta-output":
                cases.append(("watch", *ROOTS, "--scans", "1", flag, destination))
            for args in cases:
                with self.subTest(args=args):
                    self.cli(*args, status=2)
                    self.assertEqual(self.footprint(), expected)

    def test_failed_output_streams_cannot_publish(self):
        expected = self.footprint()
        for flag in FLAGS:
            for stream in ("stdout", "stderr"):
                with self.subTest(flag=flag, stream=stream):
                    reader, writer = os.pipe()
                    os.close(reader)
                    with os.fdopen(writer, "wb") as broken:
                        p = subprocess.run(
                            [CLI, *self.check, "--stats", flag, self.out / "never"],
                            cwd=self.base, stdin=subprocess.DEVNULL, timeout=8,
                            stdout=broken if stream == "stdout" else subprocess.PIPE,
                            stderr=broken if stream == "stderr" else subprocess.PIPE,
                        )
                    self.assertEqual(p.returncode, 2, p)
                    self.assertEqual(self.footprint(), expected)

    def test_failed_staging_write_cleans_up(self):
        def cap_file_size():
            resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))

        expected = self.footprint()
        for flag in FLAGS:
            self.cli(*self.check, flag, self.out / "never", status=2, preexec_fn=cap_file_size)
            self.assertEqual(self.footprint(), expected)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main(verbosity=2)

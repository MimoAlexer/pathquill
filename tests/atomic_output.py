"""Black-box snapshot --output checks. Run this script with ./pathquill."""

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()


class AtomicOutput(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-output-")
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.root = self.base / "tree"
        self.out = self.base / "tree-backup"  # Shares the root's lexical prefix.
        self.root.mkdir()
        self.out.mkdir()
        (self.root / "a.txt").write_bytes(b"original\n")
        (self.root / "omit.tmp").write_bytes(b"ignored\n")
        self.args = ("snapshot", "--root", "SRC=tree", "--exclude", "**/*.tmp")

    def invoke(self, *args, status=0, **options):
        result = subprocess.run(
            [CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=8, **options,
        )
        self.assertEqual(result.returncode, status, (args, result))
        if status:
            self.assertTrue(result.stderr, args)
            self.assertFalse(result.stdout, args)
        return result.stdout

    def assert_private_snapshot(self, target, expected):
        info = target.lstat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(target.read_bytes(), expected)
        self.invoke("verify", target)

    def test_private_canonical_output(self):
        # Cross the 64 KiB streaming buffer, then validate the final short flush.
        for i in range(512):
            (self.root / f"item-{i:03}.txt").write_bytes(bytes([i % 256]))
        raw = self.invoke(*self.args)
        self.assertGreater(len(raw), 65536)
        self.assertNotIn(b"omit.tmp", raw)
        for mask in (0, 0o777):
            target = self.out / f"baseline {mask}=sealed.ndjson"
            stdout = self.invoke(*self.args, "--output", target.relative_to(self.base),
                                 umask=mask)
            self.assertEqual(stdout, b"")
            self.assert_private_snapshot(target, raw)
            self.assertEqual(self.invoke("check", target, "--root", "SRC=tree"), b"")
        self.assertEqual(len(list(self.out.iterdir())), 2)

    def test_exact_file_size_limit(self):
        # The public binary handles SIGXFSZ. Crossing the boundary must fail
        # cleanly even after a full buffer has already been written.
        for n in range(500):
            (self.root / f"entry-{n:04}").write_bytes(f"{n}".encode())
        expected = self.invoke(*self.args)
        self.assertGreater(len(expected), 65537)
        target = self.out / "big.ndjson"
        limited = """
import os, resource, sys
limit = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
os.execv(sys.argv[2], sys.argv[2:])
"""
        for limit in (65535, 65536, 65537, len(expected) - 1, len(expected)):
            with self.subTest(limit=limit):
                result = subprocess.run(
                    [sys.executable, "-c", limited, str(limit), CLI, *self.args,
                     f"--output={target}"], cwd=self.base, stdin=subprocess.DEVNULL,
                    capture_output=True, timeout=8)
                self.assertEqual(result.stdout, b"")
                if limit < len(expected):
                    self.assertEqual(result.returncode, 2, result)
                    self.assertTrue(result.stderr)
                    self.assertEqual(list(self.out.iterdir()), [])
                else:
                    self.assertEqual(result.returncode, 0, result)
                    self.assert_private_snapshot(target, expected)

    def test_existing_objects_are_untouched(self):
        target = self.out / "keep"
        target.write_bytes(b"do not overwrite")
        os.link(target, self.out / "hardlink")
        (self.out / "link").symlink_to("keep")
        (self.out / "dangling").symlink_to("must-not-be-created")
        (self.out / "directory").mkdir()
        os.mkfifo(self.out / "fifo")
        items = {p: p.lstat() for p in self.out.iterdir()}
        for path in items:
            with self.subTest(path=path.name):
                self.invoke(*self.args, "--output", path, status=2)
        self.assertEqual(set(self.out.iterdir()), set(items))
        for path, old in items.items():
            now = path.lstat()
            self.assertEqual((now.st_ino, now.st_mode), (old.st_ino, old.st_mode))
        self.assertEqual(target.read_bytes(), b"do not overwrite")
        self.assertEqual(list((self.out / "directory").iterdir()), [])

    def test_symlink_parents_never_redirect_creation(self):
        (self.base / "alias").symlink_to(self.out, target_is_directory=True)
        self.invoke(*self.args, "--output", "alias/new", status=2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_all_roots_checked_even_for_excluded_subtrees(self):
        second = self.base / "other"
        second.mkdir()
        hidden = second / "excluded"
        hidden.mkdir()
        nested = hidden / "nested"
        nested.mkdir()
        args = (*self.args, "--root", "ALT=other", "--exclude", "excluded")
        for path in [self.root / "baseline", second / "baseline",
                     hidden / "baseline", nested / "baseline",
                     "tree-backup/../other/excluded/nested/baseline"]:
            with self.subTest(path=path):
                self.invoke(*args, "--output", path, status=2)
        self.assertEqual({p.name for p in self.root.iterdir()}, {"a.txt", "omit.tmp"})
        self.assertEqual(list(second.iterdir()), [hidden])
        self.assertEqual(list(hidden.iterdir()), [nested])
        self.assertEqual(list(nested.iterdir()), [])

    def test_scan_and_usage_errors_leave_no_output(self):
        target = self.out / "new"
        self.invoke(*self.args, "--root", "ALT=missing", "--output", target, status=2)
        self.invoke(*self.args, "--output", target, "--output", self.out / "b", status=2)
        self.invoke(*self.args, "--output", str(target) + "/", status=2)
        self.invoke(*self.args, "--output", "", status=2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_write_failure_does_not_publish_or_leave_temporary_files(self):
        # Only this child gets a file-size limit. Ignoring SIGXFSZ makes writes
        # return EFBIG after a partial write. Diagnostics still go to a pipe.
        limited = """
import os, resource, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))
os.execv(sys.argv[1], sys.argv[1:])
"""
        self.assertGreater(len(self.invoke(*self.args)), 64)
        result = subprocess.run(
            [sys.executable, "-c", limited, CLI, *self.args, "--output", self.out / "bad"],
            cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
        )
        self.assertEqual(result.returncode, 2, result)
        self.assertTrue(result.stderr)
        self.assertFalse(result.stdout)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_concurrent_writers_do_not_overwrite_one_another(self):
        # Two distinct payloads make a losing writer's accidental overwrite visible.
        other = self.base / "alternate"
        other.mkdir()
        (other / "b.txt").write_bytes(b"alternate\n")
        commands = [self.args, ("snapshot", "--root", "SRC=alternate")]
        expected = [self.invoke(*args) for args in commands]
        self.assertNotEqual(*expected)
        target = self.out / "race"
        gate = """
import os, sys
os.write(1, b'R')
os.read(0, 1)
os.execv(sys.argv[1], sys.argv[1:])
"""
        with ExitStack() as processes:
            workers = [
                processes.enter_context(subprocess.Popen(
                    [sys.executable, "-c", gate, CLI, *args, "--output", target],
                    cwd=self.base, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                ))
                for args in commands
            ]
            for worker in workers:
                self.assertEqual(worker.stdout.read(1), b"R")
            for worker in workers:
                worker.stdin.write(b"G")
                worker.stdin.flush()
            outputs = [worker.communicate(timeout=8) for worker in workers]
            statuses = [worker.returncode for worker in workers]
        self.assertEqual(sorted(statuses), [0, 2], outputs)
        self.assertEqual([out for out, _ in outputs], [b"", b""])
        self.assertTrue(outputs[statuses.index(2)][1])
        self.assert_private_snapshot(target, expected[statuses.index(0)])
        self.assertEqual(list(self.out.iterdir()), [target])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main(verbosity=2)

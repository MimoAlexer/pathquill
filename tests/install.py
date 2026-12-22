"""Run python3 -B tests/install.py ./pathquill -v. All destinations are disposable."""

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else PROJECT / "pathquill").resolve()
INSTALL = PROJECT / "tools/install.py"
MAN = PROJECT / "docs/pathquill.1"
BIN = Path("bin/pathquill")
PAGE = Path("share/man/man1/pathquill.1")
NAME = "sample Δ.txt"


def line(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def metadata(data):
    return dict(kind="file", mode="0640", size=len(data), sha256=hashlib.sha256(data).hexdigest())


def snapshot(data):
    header = dict(schema="pathquill.snapshot.v1", roots=["app"], include=[], exclude=[], entries=1)
    body = line(dict(root="app", path=NAME, **metadata(data)))
    return line(dict(header, sha256=hashlib.sha256(line(header) + body).hexdigest())) + body


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq install Δ ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.cwd = self.home / "unrelated working directory"
        self.cwd.mkdir()

    def invoke(self, *args, code=0):
        result = subprocess.run(args, cwd=self.cwd, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=10, umask=0o077)
        self.assertEqual(result.returncode, code, (args, result.stderr[:500]))
        return result.stdout

    def contents(self):
        """Record all non-directory objects, including dangling links, without following links."""
        result = {}
        for parent, dirs, files in os.walk(self.home, followlinks=False):
            for name in dirs + files:
                path = Path(parent) / name
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode):
                    continue
                data = os.readlink(path) if stat.S_ISLNK(info.st_mode) else path.read_bytes()
                result[path] = info.st_ino, info.st_mode, info.st_mtime_ns, data
        return result

    def refuse(self, *args):
        before = self.contents()
        self.invoke(sys.executable, "-B", INSTALL, *args, code=2)
        self.assertEqual(self.contents(), before, args)

    def installed(self, prefix, *flags):
        prior = self.contents()
        self.invoke(sys.executable, "-B", INSTALL, *flags)
        after = self.contents()
        self.assertEqual(set(after), set(prior) | {prefix / BIN, prefix / PAGE})
        for path in prior:
            self.assertEqual(after[path], prior[path])
        for rel, source, mode in ((BIN, CLI, 0o755), (PAGE, MAN, 0o644)):
            result = prefix / rel
            self.assertEqual(result.lstat().st_mode, stat.S_IFREG | mode)
            self.assertFalse(result.samefile(source))
            self.assertEqual(result.read_bytes(), source.read_bytes())
        self.refuse(*flags)
        return prefix / BIN

    def test_installed_executable_operates_from_an_unrelated_directory(self):
        prefix = self.home / "local path" / "工具"
        prefix.mkdir(parents=True)
        (prefix / "keep").write_bytes(b"user data")
        executable = self.installed(prefix, "--prefix", prefix)
        version = self.invoke(executable, "--version")
        self.assertIn(b"pathquill", version.lower())
        self.assertEqual(version, self.invoke(CLI, "--version"))
        tree = self.home / "source = Δ"
        tree.mkdir()
        bind = ("--root", f"app={tree}")
        first, second = b"old data\n", b"new data\n"
        path = tree / NAME
        path.write_bytes(first)
        path.chmod(0o640)
        baseline = self.home / "before.pq"
        self.assertEqual(self.invoke(executable, "snapshot", *bind, "--output", baseline), b"")
        self.assertEqual(baseline.read_bytes(), snapshot(first))
        self.assertEqual(self.invoke(executable, "check", baseline, *bind), b"")
        path.write_bytes(second)
        final = self.home / "after.pq"
        final.write_bytes(self.invoke(executable, "snapshot", *bind))
        self.assertEqual(final.read_bytes(), snapshot(second))
        event = line(dict(schema="pathquill.change.v1", root="app", path=NAME, event="modified",
                          before=metadata(first), after=metadata(second)))
        self.assertEqual(self.invoke(executable, "diff", baseline, final, "--check", code=1), event)
        self.assertEqual(self.invoke(executable, "check", baseline, *bind, code=1), event)

    def test_destdir_prepends_the_absolute_prefix(self):
        # Even an installer accidentally ignoring --destdir stays in this sandbox.
        prefix = self.home / "uninstalled prefix" / "λ"
        stage = self.home / "package stage"
        stage.mkdir()
        target = stage / prefix.relative_to(prefix.anchor)
        executable = self.installed(target, "--destdir", stage, "--prefix", prefix)
        self.assertEqual(self.invoke(executable, "--version"), self.invoke(CLI, "--version"))
        self.assertFalse(prefix.exists())

    def test_conflicts_are_detected_before_the_other_destination_is_written(self):
        for occupied, other, source in ((BIN, PAGE, CLI), (PAGE, BIN, MAN)):
            for case in ("different", "identical", "directory"):
                with self.subTest(occupied=occupied, case=case):
                    prefix = self.home / occupied.name / case
                    path = prefix / occupied
                    path.parent.mkdir(parents=True)
                    if case == "directory":
                        path.mkdir()
                    else:
                        path.write_bytes(source.read_bytes() if case == "identical" else b"preserve")
                    sibling = (prefix / other).parent
                    sibling.mkdir(parents=True)
                    # A write followed by cleanup still changes directory mtime.
                    os.utime(sibling, (1000000000, 1000000000))
                    stamp = sibling.stat().st_mtime_ns
                    self.refuse("--prefix", prefix)
                    self.assertEqual(sibling.stat().st_mtime_ns, stamp)
                    self.assertTrue(path.is_dir() if case == "directory" else path.is_file())

    def test_parent_and_final_symlinks_are_refused(self):
        for i, part in enumerate((Path("."), BIN.parent, Path("share"), Path("share/man"), PAGE.parent)):
            with self.subTest(parent=part):
                prefix = self.home / f"parent {i}"
                link = prefix / part
                target = self.home / f"inside {i}"
                target.mkdir()
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target, target_is_directory=True)
                self.refuse("--prefix", prefix)
        stage = self.home / "stage link"
        stage.symlink_to(self.cwd, target_is_directory=True)
        self.refuse("--prefix", self.home / "staged prefix", "--destdir", stage / "package")
        for part in (BIN, PAGE):
            for dangling in (False, True):
                with self.subTest(final=part, dangling=dangling):
                    prefix = self.home / f"leaf {part.name} {dangling}"
                    link = prefix / part
                    link.parent.mkdir(parents=True)
                    target = self.home / f"protected {part.name} {dangling}"
                    if not dangling:
                        target.write_bytes(b"preserve")
                    link.symlink_to(target)
                    self.refuse("--prefix", prefix)
                    self.assertEqual(target.exists(), not dangling)

    def test_absolute_nonempty_paths_and_argument_validation(self):
        prefix, stage = self.home / "prefix", self.home / "stage"
        stage.mkdir()
        # Relative spellings remain disposable even when anchored to / or cwd.
        relative = (self.home / "relative").relative_to(self.home.anchor)
        parent = self.home / "child" / ".." / "sibling"
        for args in (
            ("--destdir", stage), ("--destdir", stage, "--prefix"),
            ("--prefix", prefix, "--destdir"), ("--prefix", prefix, "--unknown"),
            ("--destdir", stage, "--prefix", ""), ("--prefix", prefix, "--destdir", ""),
            ("--prefix", relative, "--destdir", stage), ("--prefix", prefix, "--destdir", relative),
            ("--prefix", parent), ("--prefix", prefix, "--destdir", parent),
        ):
            with self.subTest(args=args):
                self.refuse(*args)


if __name__ == "__main__":
    unittest.main()

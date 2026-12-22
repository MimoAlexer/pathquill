"""Exercise the literal Make entry point, two publication races and manual examples."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CLI = Path(sys.argv.pop(1)).resolve()
TOOL = ROOT / "tools/install.py"
MAN = ROOT / "docs/pathquill.1"
spec = importlib.util.spec_from_file_location("pathquill_installer", TOOL)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
BIN = Path("bin/pathquill")
PAGE = Path("share/man/man1/pathquill.1")


class InstallFaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq install tests ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = dict(os.environ)
        for name in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKEFILES",
                     "GNUMAKEFLAGS", "PREFIX", "DESTDIR", "PYTHON"):
            self.env.pop(name, None)

    def make(self, *settings, success=True):
        result = subprocess.run(["make", "-s", "install", *settings], cwd=ROOT,
                                env=self.env, capture_output=True, timeout=25, umask=0o077)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    @staticmethod
    def files(path):
        return sorted(p.relative_to(path) for p in path.rglob("*") if not p.is_dir())

    def test_literal_make_operands_and_modes(self):
        prefix = self.home / "not expanded $(error expanded) #! '$HOME'"
        stage = self.home / "a ; b & c (staging) $D"
        dest = stage / prefix.relative_to(prefix.anchor)
        dest.mkdir(parents=True)
        dest.chmod(0o711)
        self.make(f"PREFIX={prefix}", f"DESTDIR={stage}")
        self.assertEqual(self.files(stage), [dest.relative_to(stage) / BIN,
                                             dest.relative_to(stage) / PAGE])
        self.assertFalse(prefix.exists())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o711)
        self.assertEqual((dest / BIN).read_bytes(), CLI.read_bytes())
        self.assertEqual((dest / PAGE).read_bytes(), MAN.read_bytes())
        self.make(f"PREFIX={prefix}", f"DESTDIR={stage}", success=False)
        self.make(f"DESTDIR={self.home / 'absent'}", success=False)
        self.assertFalse((self.home / "absent").exists())

    def test_installed_manual_examples(self):
        prefix = self.home / "installed"
        self.make(f"PREFIX={prefix}")
        text = (prefix / PAGE).read_text(encoding="ascii").replace(r"\-", "-")
        commands = re.findall(r'^\.BI "([a-z]+) ', text, re.M)
        help_text = subprocess.check_output([prefix / BIN, "--help"], timeout=10).decode()
        self.assertCountEqual(commands, re.findall(r"^  ([a-z]+) +[A-Z]", help_text.split("\nCommands\n")[1].split("\n\n")[0], re.M))
        examples = re.findall(r"^\.nf\n(.*?)^\.fi$", text, re.M | re.S)
        self.assertEqual(len(examples), 2)
        # Decode literal commands without giving a shell access to the page.
        runs = [[shlex.split(c) for c in example.replace("\\e\n", "").splitlines()
                 if c.strip().startswith("pathquill ")] for example in examples]
        self.assertEqual([[c[1] for c in row] for row in runs],
                         [["compare"], ["snapshot", "watch", "inspect"]])

        def run(cmd):
            self.assertFalse(any(x.startswith("/") or ".." in x.split("/") for x in cmd))
            p = subprocess.run([prefix / BIN, *cmd[1:]], cwd=self.home, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=15)
            self.assertEqual(p.returncode, 0, p.stderr)
            return list(map(json.loads, p.stdout.splitlines()))

        (self.home / "old").mkdir()
        (self.home / "new").mkdir()
        (self.home / "old/current.txt").write_bytes(b"Guide\n")
        (self.home / "new/guide.txt").write_bytes(b"Guide\n")
        (self.home / "new/current.txt").symlink_to("guide.txt")
        self.assertEqual([r["event"] for r in run(runs[0][0])], ["replaced"])
        (self.home / "build/assets").mkdir(parents=True)
        self.assertEqual(run(runs[1][0]), [])
        (self.home / "build/assets/status.txt").write_bytes(b"Ready\n")
        self.assertEqual([r["event"] for r in run(runs[1][1])], ["added"])
        self.assertEqual([(r["path"], r["bytes"]) for r in run(runs[1][2])], [("assets", 6)])

    def test_concurrent_installers_do_not_mix_pairs(self):
        def invoke(_):
            return subprocess.run([sys.executable, "-I", "-S", "-B", TOOL, "--prefix", self.home],
                                  cwd=self.home, capture_output=True, timeout=20).returncode
        with ThreadPoolExecutor(max_workers=3) as workers:
            self.assertEqual(sorted(workers.map(invoke, range(3))), [0, 2, 2])
        self.assertEqual(self.files(self.home), [BIN, PAGE])
        self.assertEqual((self.home / BIN).read_bytes(), CLI.read_bytes())
        self.assertEqual((self.home / PAGE).read_bytes(), MAN.read_bytes())

    def test_second_copy_failure_publishes_neither_name(self):
        with patch.object(installer.os, "fsync", side_effect=[None, OSError("disk full")]):
            with self.assertRaisesRegex(OSError, "disk full"):
                installer.install(self.home.parts[1:], ())
        self.assertEqual(self.files(self.home), [])

    def test_competing_final_file_survives_either_publication(self):
        original = os.link
        for other in (PAGE, BIN):
            top = self.home / other.name

            def race(src, dst, **kwargs):
                if dst == other.name:
                    (top / other).write_bytes(b"competing file")
                original(src, dst, **kwargs)

            with patch.object(installer.os, "link", side_effect=race):
                with self.assertRaises((ValueError, FileExistsError)) as err:
                    installer.install(top.parts[1:], ())
            self.assertEqual((top / other).read_bytes(), b"competing file")
            self.assertEqual(self.files(top), [PAGE] if other == PAGE else [BIN, PAGE])
            if other == BIN:
                self.assertIn("Already published pathquill.1", str(err.exception))
                self.assertEqual((top / PAGE).read_bytes(), MAN.read_bytes())

    def test_sources_are_pinned_regular_files(self):
        for name in ("source-link", "source-pipe", "docs-link"):
            with self.subTest(name=name):
                top = self.home / name
                top.mkdir()
                if name == "docs-link":
                    (top / "pathquill").write_bytes(b"generated")
                    (top / "manual").mkdir()
                    (top / "manual/pathquill.1").write_bytes(b"generated")
                    (top / "docs").symlink_to("manual", target_is_directory=True)
                elif name == "source-link":
                    (top / "regular").write_bytes(b"generated")
                    (top / "pathquill").symlink_to("regular")
                else:
                    os.mkfifo(top / "pathquill")
                prefix = top / "prefix"
                with patch.object(installer, "ROOT", top):
                    with self.assertRaises((ValueError, OSError)):
                        installer.install(prefix.parts[1:], ())
                self.assertFalse(prefix.exists())


if __name__ == "__main__":
    unittest.main()

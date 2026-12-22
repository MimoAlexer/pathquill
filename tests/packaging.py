"""Exercise the release tool with a minimal, disposable source tree."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

TOOL = Path(__file__).resolve().parents[1] / "tools" / "release.py"
FILES = ["Makefile", "src/main.cpp", "tools/native.mk", "tools/release-files.txt", "tools/release.py"]
PACKAGE = "pathquill-9.8.7-source.zip"


class Packaging(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-package-")
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.project = self.base / "fixture with spaces"
        for name in ("src", "tools"):
            (self.project / name).mkdir(parents=True)
        self.listing = self.project / "tools/release-files.txt"
        self.listing.write_text("\n".join(FILES) + "\n", encoding="utf-8")
        (self.project / "tools/release.py").write_bytes(TOOL.read_bytes())
        (self.project / "tools/native.mk").write_bytes(b"# fixture\n")
        (self.project / "src/main.cpp").write_text(
            'constexpr char version[] = "pathquill 9.8.7";\n', encoding="utf-8")
        (self.project / "unlisted.tmp").write_bytes(b"excluded by allowlist")
        (self.project / "Makefile").write_text(
            "all:\n"
            "\tprintf '%s\\n' '#!/bin/sh' 'echo pathquill 9.8.7' > pathquill\n"
            "\tchmod 700 pathquill\n"
            "test:\n"
            "\t$(PYTHON) -c 'raise SystemExit(\"controlled test failure\")'\n"
            "demo%:\n"
            "\t@true\n", encoding="utf-8")

    def run_release(self, *args, mask=0o022, ok=True, env=None):
        result = subprocess.run([sys.executable, "tools/release.py", *args],
                                cwd=self.project, capture_output=True, timeout=30,
                                env=env, umask=mask, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode == 0, ok, (result.stdout, result.stderr))
        return result

    def test_private_reproducible_archive_and_no_overwrite(self):
        output = self.project / "dist" / PACKAGE
        self.run_release(mask=0)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        original = output.read_bytes()
        with zipfile.ZipFile(output) as z:
            self.assertEqual(z.namelist(), ["pathquill/" + name for name in FILES])
            self.assertIsNone(z.testzip())
        self.run_release("--output-dir", "other dir", mask=0o022)
        second = self.project / "other dir" / PACKAGE
        self.assertEqual(stat.S_IMODE(second.stat().st_mode), 0o600)
        self.assertEqual(second.read_bytes(), original)
        self.run_release()
        output.chmod(0o644)
        self.assertIn(b"private mode", self.run_release(ok=False).stderr)
        output.chmod(0o600)
        output.write_bytes(b"existing")
        self.run_release(ok=False)
        self.assertEqual(output.read_bytes(), b"existing")

    def test_packager_required_and_symbolic_inputs_rejected(self):
        no_compiler_rules = [f for f in FILES if f != "tools/native.mk"]
        for bad in (FILES[:-1], no_compiler_rules, FILES[::-1], ["../outside", *FILES], FILES + [FILES[-1]]):
            with self.subTest(bad=bad):
                self.listing.write_text("\n".join(bad) + "\n", encoding="utf-8")
                self.run_release(ok=False)
        (self.project / "symbolic").symlink_to("src/main.cpp")
        self.listing.write_text("\n".join(sorted(FILES + ["symbolic"])) + "\n",
                                encoding="utf-8")
        self.run_release(ok=False)
        self.assertFalse((self.project / "dist" / PACKAGE).exists())

    def test_altering_the_executable_invalidates_verification(self):
        rules = self.project / "Makefile"
        original = rules.read_text(encoding="utf-8")
        change = original.replace(
            "$(PYTHON) -c 'raise SystemExit(\"controlled test failure\")'",
            "printf changed >> pathquill")
        self.assertNotEqual(change, original)
        rules.write_text(change, encoding="utf-8")
        result = self.run_release("--verify", ok=False)
        self.assertIn(b"Native SHA-256 ", result.stdout)
        self.assertIn(b"verified executable changed", result.stderr)
        self.assertFalse((self.project / "dist" / PACKAGE).exists())

    def test_inherited_make_python_cannot_skip_verification(self):
        env = dict(os.environ, PYTHON="true", PYTHONOPTIMIZE="2")
        result = self.run_release("--verify", ok=False, env=env)
        self.assertIn(b"controlled test failure", result.stderr)
        self.assertNotIn(b"PASS:", result.stdout)
        self.assertFalse((self.project / "dist" / PACKAGE).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)

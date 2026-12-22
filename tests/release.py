"""Black-box release checks. Run with python3 tests/release.py ./pathquill."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()


def rows(output):
    """Decode exactly one JSON document per physical line, even for odd names."""
    if output and not output.endswith(b"\n"):
        raise AssertionError("unterminated NDJSON record")
    return [json.loads(line.decode("utf-8")) for line in output.split(b"\n")[:-1]]


class Release(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-release-")
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)
        self.root = self.home / "input = tree"
        self.root.mkdir()
        self.source = ("--root", f"src={self.root}")

    def invoke(self, *args, expected=0, stdout=subprocess.PIPE):
        # A clean working directory catches dependencies on files beside the build.
        result = subprocess.run(
            [CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL, stdout=stdout,
            stderr=subprocess.PIPE, timeout=5, check=False,
        )
        if expected is None:
            self.assertGreaterEqual(result.returncode, 2, (args, result))
            self.assertTrue(result.stderr, args)
            self.assertFalse(result.stdout, args)
        else:
            self.assertEqual(result.returncode, expected, (args, result.stderr))
        return result

    def snapshot(self, *args):
        data = self.invoke("snapshot", *self.source, *args).stdout
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(os.fsencode(self.home), data)
        return data

    def test_discovery_and_usage(self):
        help_text = self.invoke("--help").stdout.lower()
        for name in (b"snapshot", b"diff", b"watch"):
            self.assertIn(name, help_text)
        self.assertIn(b"pathquill", self.invoke("--version").stdout.lower())
        for args in [
            ("snapshot",),
            ("snapshot", "--root", "src=missing"),
            ("snapshot", "--root", f"bad/name={self.root}"),
            ("snapshot", *self.source, *self.source),
            ("snapshot", *self.source, "--include", "a/**b"),
            ("snapshot", *self.source, "--unknown"),
            ("watch", *self.source, "--scans", "0"),
            ("watch", *self.source, "--scans", "1", "--interval-ms", "0"),
            ("watch", *self.source, "--scans", "1", "--debounce-ms", "-1"),
            ("watch", *self.source, "--scans", "9999999999999999999999"),
        ]:
            with self.subTest(args=args):
                self.invoke(*args, expected=None)

    def test_flag_like_values_are_explicit(self):
        (self.root / "--stats").write_bytes(b"literal filename")
        for args in [
            ("snapshot", *self.source, "--output", "--stats"),
            ("snapshot", *self.source, "--exclude", "--output=base"),
            ("snapshot", *self.source, "--include", "-h"),
            ("watch", *self.source, "--checkpoint", "--scans=1"),
            ("unknown", "--help"),
        ]:
            with self.subTest(args=args):
                result = self.invoke(*args, expected=None)
                self.assertEqual(result.returncode, 2)
        self.assertEqual(list(self.home.iterdir()), [self.root])
        self.invoke("snapshot", *self.source, "--exclude=--stats", "--output=--stats")
        self.assertEqual(self.invoke("inspect", "--", "--stats").stdout, b"")
        self.assertIn(b"inspect", self.invoke("inspect", "--help").stdout)

    def test_failed_requested_stats_prevent_publication(self):
        saved = self.home / "before"
        saved.write_bytes(self.snapshot())
        target = self.home / "must-not-exist"
        (self.root / "entry").write_bytes(b"test data")
        for args in [
            ("snapshot", *self.source),
            ("snapshot", *self.source, "--output", target),
            ("watch", *self.source, "--checkpoint", target, "--scans", "1"),
            ("check", saved, *self.source),
        ]:
            with self.subTest(args=args):
                read_end, write_end = os.pipe()
                os.close(read_end)
                with os.fdopen(write_end, "wb") as stream:
                    result = subprocess.run([CLI, *args, "--stats"], cwd=self.home,
                                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=stream, timeout=8)
                self.assertEqual(result.returncode, 2, result)
                self.assertEqual(result.stdout, b"")
                self.assertFalse(target.exists())

    def test_canonical_filters_and_relocation(self):
        clone = self.home / "copy"
        clone.mkdir()
        for tree in (self.root, clone):
            (tree / "report.txt").write_bytes(b"same bytes")
        filters = ("--include", "**/*.txt", "--include", "*.log")
        original = self.snapshot(*filters)
        other = self.invoke("snapshot", "--root", "src=copy", *filters[2:], *filters[:2])
        self.assertEqual(original, other.stdout)

    def test_root_symlinks_and_symlink_ancestors_rejected(self):
        (self.root / "child").mkdir()
        (self.home / "alias").symlink_to(self.root, target_is_directory=True)
        for path in ("alias", "alias/", "alias/child"):
            self.invoke("snapshot", "--root", f"src={path}", expected=None)

    def test_links_loops_and_fifo(self):
        neighbor = self.home / "neighbor"
        neighbor.mkdir()
        (neighbor / "hidden").write_bytes(b"out of scope")
        (self.root / "escape").symlink_to("../neighbor")
        (self.root / "loop").symlink_to(".")
        (self.root / "broken").symlink_to("missing")
        os.mkfifo(self.root / "pipe")
        data = self.snapshot()
        self.assertEqual(
            [(entry["path"], entry["kind"]) for entry in rows(data)[1:]],
            [("broken", "symlink"), ("escape", "symlink"), ("loop", "symlink"),
             ("pipe", "fifo")],
        )
        (neighbor / "hidden").write_bytes(b"changed outside the root")
        self.assertEqual(self.snapshot(), data)

    def test_byte_names_and_line_framing(self):
        raw = b"name-\xff"
        odd = 'line\n"tab\t\\end'
        (self.root / odd).write_bytes(b"")
        (self.root / os.fsdecode(raw)).write_bytes(b"")
        os.symlink(b"target-\xfe", os.fsencode(self.root / "ref"))
        data = self.snapshot()
        _, first, second, link = rows(data)
        self.assertEqual(first["path"], odd)
        self.assertIsNone(second["path"])
        self.assertEqual(second["path_hex"], raw.hex())
        self.assertIsNone(link["target"])
        self.assertEqual(link["target_hex"], b"target-\xfe".hex())
        manifest = self.home / "bytes.ndjson"
        manifest.write_bytes(data)
        self.assertEqual(self.invoke("diff", "--check", manifest, manifest).stdout, b"")
        (self.root / os.fsdecode(raw)).write_bytes(b"new")
        updated = self.home / "updated.ndjson"
        updated.write_bytes(self.snapshot())
        change, = rows(self.invoke("diff", manifest, updated).stdout)
        self.assertIsNone(change["path"])
        self.assertEqual(change["path_hex"], raw.hex())
        self.assertEqual(change["event"], "modified")

    def test_rejects_output_under_root(self):
        with (self.root / "out.ndjson").open("wb") as output:
            self.invoke("snapshot", *self.source, expected=None, stdout=output)
        self.assertEqual((self.root / "out.ndjson").stat().st_size, 0)

    def test_output_errors_are_reported_without_aborting(self):
        # A read-only fd models a failed write without requiring a full disk.
        # Closing the read end before launch also makes EPIPE deterministic.
        sink = self.home / "unwritable"
        sink.write_bytes(b"")
        with sink.open("rb") as output:
            result = self.invoke("snapshot", *self.source, expected=None, stdout=output)
            self.assertEqual(result.returncode, 2)
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as output:
            result = self.invoke("snapshot", *self.source, expected=None, stdout=output)
            self.assertEqual(result.returncode, 2)

    def test_diff_exit_status_and_integrity(self):
        old, new = self.home / "old", self.home / "new"
        old.write_bytes(self.snapshot())
        for name in ("alpha.txt", "zulu.txt"):
            (self.root / name).write_bytes(b"payload")
        valid = self.snapshot()
        new.write_bytes(valid)
        changes = self.invoke("diff", old, new).stdout
        self.assertEqual(self.invoke("diff", "--check", old, new, expected=1).stdout, changes)
        self.assertEqual([row["path"] for row in rows(changes)], ["alpha.txt", "zulu.txt"])
        # Corruption at the very end must not leak a partial diff to downstream tools.
        lines = valid.splitlines(keepends=True)
        for variant in [
            b"", b"{}\n", valid + b"{", b"".join(lines[:-1]),
            valid + lines[-1], valid.replace(b"zulu.txt", b"zulu.csv"),
            self.snapshot("--exclude", "**/*.bak"),
            self.invoke("snapshot", "--root", f"other={self.root}").stdout,
        ]:
            with self.subTest(variant=variant):
                new.write_bytes(variant)
                self.invoke("diff", "--check", old, new, expected=None)

    def test_baseline_is_quiet(self):
        (self.root / "exists").write_bytes(b"one")
        result = self.invoke("watch", *self.source, "--scans", "1",
                             "--interval-ms", "20", "--debounce-ms", "100")
        self.assertIn(b"ready", result.stderr.lower())
        self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve()
    unittest.main(verbosity=2)

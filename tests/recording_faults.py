"""Recording discovery, directory identity and publication failure cases."""

import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

import chain as w


PAUSE = Path(sys.argv.pop(1)).resolve(strict=True)
SOURCE = ("--recording", "archive")
SAVE = ("--output", "out/saved")
MAX = 2**64 - 1


def step(number):
    return f"step-{number:020d}.delta"


class RecordingFaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-recording-faults-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.folder = self.home / "archive"
        self.folder.mkdir()
        self.out = self.home / "out"
        self.out.mkdir()
        a = w.inventory(48)
        b = w.update(a, w.RAW, puts={w.FRESH: w.file(b"preview")})
        c = w.update(b, w.FRESH, puts={w.CHILD: w.file(b"published")})
        self.a, self.b, self.c = a, b, c
        self.files = {"base.pq": w.snapshot(a)[0], step(7): w.patch(a, b), step(81): w.patch(b, c)}
        for name, data in reversed(list(self.files.items())):
            (self.folder / name).write_bytes(data)

    def reject(self, *args, limits=None):
        p = subprocess.run([w.CLI, *args], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=12, preexec_fn=limits)
        self.assertEqual((p.returncode, p.stdout), (2, b""), (args, p.stderr))
        self.assertTrue(p.stderr, args)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_names_are_exact_and_positive_with_uint64_range(self):
        for i, extra in enumerate((step(0), step(MAX + 1), "step-1.delta", "step-0004.delta",
                                   step(1) + ".tmp", step(1).upper(), "other", ".hidden",
                                   "step-" + "a" * 20 + ".delta", "step-+" + "1" * 19 + ".delta",
                                   "step-" + "1" * 21 + ".delta", "step-1\n.delta",
                                   os.fsdecode(b"step-\xfe.delta"))):
            folder = self.home / f"bad {i}"
            folder.mkdir()
            (folder / "base.pq").write_bytes(self.files["base.pq"])
            (folder / extra).write_bytes(w.patch(self.a, self.a))
            self.reject("replay", "--recording", folder, *SAVE)
            self.assertEqual({x.name for x in folder.iterdir()}, {"base.pq", extra})
        (self.folder / step(MAX)).write_bytes(w.patch(self.c, self.c))
        p = subprocess.run([w.CLI, "replay", *SOURCE], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=15)
        self.assertEqual((p.returncode, p.stdout), (0, w.snapshot(self.c)[0]), p.stderr)

    def test_scope_and_same_directory_aliases(self):
        for name in ("history", "verify", "replay", "squash", "diff"):
            self.reject(name, *SOURCE, *SOURCE)
            self.reject(name, *SOURCE, "archive/base.pq")
            self.reject(name, "--recording=")
        self.reject("history", *SOURCE, "--step", "part")
        self.reject("history", *SOURCE, "--stream-steps")
        self.reject("diff", *SOURCE, "archive/base.pq")
        self.reject("snapshot", *SOURCE)
        self.reject("watch", *SOURCE, "--scans", "1")
        self.reject("check", *SOURCE)
        for command in ("verify", "replay", "squash", "history", "diff"):
            for target in ("archive/other", "archive/../archive/other", "archive/./new.pq"):
                self.reject(command, *SOURCE, "--output", target)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, self.files)

    def test_root_symlink_missing_base_member_symlink_fifo_and_nested_directory(self):
        (self.home / "alias").symlink_to("archive")
        self.reject("verify", "--recording", "alias")
        self.reject("verify", "--recording", "absent")
        self.reject("verify", "--recording", "archive/base.pq")
        for kind in ("empty", "no-base", "base-link", "step-link", "fifo", "nested"):
            with self.subTest(kind=kind):
                folder = self.home / kind
                folder.mkdir()
                if kind == "base-link":
                    (folder / "base.pq").symlink_to(self.folder / "base.pq")
                elif kind not in ("empty", "no-base"):
                    (folder / "base.pq").write_bytes(self.files["base.pq"])
                leaf = folder / step(7)
                if kind == "step-link":
                    leaf.symlink_to(self.folder / step(7))
                elif kind == "fifo":
                    os.mkfifo(leaf)
                elif kind == "nested":
                    leaf.mkdir()
                elif kind == "no-base":
                    leaf.write_bytes(self.files[step(7)])
                self.reject("history", "--recording", folder, "--summary")

    def test_late_member_aliases_cannot_receive_output_or_parse_diagnostics(self):
        target = self.folder / step(81)
        alias = self.home / "audit"
        os.link(target, alias)
        with alias.open("ab") as redirected:
            for parameters, output in [((), dict(stdout=redirected, stderr=subprocess.PIPE)),
                                       (("--unknown",), dict(stderr=redirected, stdout=subprocess.PIPE))]:
                p = subprocess.run([w.CLI, "verify", *SOURCE, *parameters], cwd=self.home,
                                   stdin=subprocess.DEVNULL, timeout=10, **output)
                self.assertEqual(p.returncode, 2)
                self.assertEqual(target.read_bytes(), self.files[step(81)])

    def test_descriptor_exhaustion_leaves_no_staged_file(self):
        identity = w.patch(self.c, self.c)
        for n in range(82, 125):
            (self.folder / step(n)).write_bytes(identity)
        self.reject("verify", *SOURCE, "--stream-steps", limits=w.limit_descriptors)
        self.reject("replay", *SOURCE, "--stream-steps", *SAVE, limits=w.limit_descriptors)
        p = subprocess.run([w.CLI, "replay", *SOURCE], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=15, preexec_fn=w.limit_descriptors)
        self.assertEqual((p.returncode, p.stdout), (0, w.snapshot(self.c)[0]), p.stderr)

    def paused(self, edit, *args):
        with subprocess.Popen([PAUSE, *args], cwd=self.home, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, stdin=subprocess.PIPE,
                              env=dict(os.environ, PATHQUILL_TEST_WAIT="1")) as child:
            try:
                self.assertTrue(select.select([child.stderr], [], [], 10)[0])
                self.assertEqual(child.stderr.readline(), b"rewind pending\n")
                self.assertFalse((self.out / "saved").exists())
                edit()
                data, err = child.communicate(input=b"g", timeout=15)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
        self.assertEqual((child.returncode, data), (2, b""), err)
        self.assertTrue(err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_replaced_directory_blocks_streamed_publication(self):
        def swap():
            self.folder.rename(self.home / "former")
            self.folder.mkdir()
            for name, data in self.files.items():
                (self.folder / name).write_bytes(data)
        self.paused(swap, "replay", *SOURCE, "--stream-steps", *SAVE)

    def test_replaced_directory_blocks_verification_receipt(self):
        def swap():
            self.folder.rename(self.home / "former")
            self.folder.mkdir()
            for name, data in self.files.items():
                (self.folder / name).write_bytes(data)
        self.paused(swap, "verify", *SOURCE, "--stream-steps", *SAVE)

    def test_replaced_early_member_invalidates_summary_despite_identical_bytes(self):
        def replace():
            leaf = self.folder / step(7)
            leaf.rename(self.home / "retired")
            leaf.write_bytes(self.files[step(7)])
        self.paused(replace, "history", *SOURCE, "--summary")

    def test_in_place_change_after_first_delta_is_consumed_blocks_receipt(self):
        def overwrite():
            (self.folder / step(7)).write_bytes(w.patch(self.a, self.a))
        self.paused(overwrite, "verify", *SOURCE)

    def test_cutoff_checks_skipped_metadata_on_publication(self):
        def replace():
            later = self.folder / step(81)
            later.rename(self.home / "detached")
            later.write_bytes(self.files[step(81)])
        self.paused(replace, "replay", *SOURCE, "--through-scan", "8", "--stream-steps", *SAVE)

    def test_cutoff_protects_skipped_file_aliases_and_refuses_invalid_types(self):
        alias = self.home / "alias"
        os.link(self.folder / step(81), alias)
        for stream in ("stdout", "stderr"):
            with alias.open("ab") as sink:
                streams = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                streams[stream] = sink
                p = subprocess.run([w.CLI, "verify", *SOURCE, "--through-scan", "0"],
                                   cwd=self.home, stdin=subprocess.DEVNULL, timeout=10, **streams)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(alias.read_bytes(), self.files[step(81)])
        (self.folder / step(100)).symlink_to("base.pq")
        self.reject("verify", *SOURCE, "--through-scan=0")

    def test_cutoff_arguments_and_publication(self):
        for cmd in ("verify", "history", "replay", "squash"):
            for value in ("", "-1", "+3", "1.2", "2x", str(MAX + 1)):
                self.reject(cmd, *SOURCE, f"--through-scan={value}")
            for n in (0, MAX):
                arg = f"--through-scan={n}"
                self.reject(cmd, "archive/base.pq", arg)
                self.reject(cmd, *SOURCE, arg, arg)
        for cmd in ("verify", "replay", "squash", "history"):
            self.reject(cmd, *SOURCE, "--through-scan=0", "--output", "archive/new")
        self.reject("verify", "--through-scan=0", *SOURCE, "archive/base.pq")
        self.reject("history", *SOURCE, "--through-scan", "81", "--step", "other.delta")

    def test_new_member_blocks_compact_delta_without_outgoing_bytes(self):
        self.paused(lambda: (self.folder / step(86)).write_bytes(w.patch(self.c, self.c)),
                    "squash", *SOURCE)


if __name__ == "__main__":
    unittest.main()

"""Black-box parallel scan checks. Run python3 tests/jobs.py ./pathquill."""

import hashlib
import json
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
INSTRUMENTED = False


def records(data):
    if data and not data.endswith(b"\n"):
        raise AssertionError("unterminated NDJSON record")
    return [json.loads(line.decode()) for line in data.split(b"\n")[:-1]]


class Jobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-jobs-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.roots = ("--root", "Z=z", "--root", "A=a")
        self.filters = ("--exclude", "**/*.tmp", "--exclude", "ignored")
        self.snapshot = ("snapshot", *self.roots, *self.filters)
        for folder in ("a", "z", "neighbor"):
            (self.base / folder).mkdir()

    def cli(self, *args, status=0, stdout=subprocess.PIPE, **options):
        p = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           stdout=stdout, stderr=subprocess.PIPE, timeout=15, **options)
        self.assertEqual(p.returncode, status, (args, p.stderr))
        if status == 2:
            self.assertTrue(p.stderr, args)
            self.assertFalse(p.stdout, args)
        return p

    def normalize(self, data):
        rows = records(data)
        self.assertTrue(rows)
        for n, row in enumerate(rows, 1):
            self.assertEqual((row["schema"], row["scan"]), ("pathquill.scan.v1", n))
            self.assertGreaterEqual(row.pop("elapsed_us"), 0)
            self.assertEqual(row["retries"], 0)
            self.assertEqual(row["files"], row["hashed_files"] + row["cache_hits"])
        return rows

    def populate(self):
        # Vary completion order, including reads spanning the 128 KiB boundary.
        sizes = (0, 3, 65535, 131071, 131072, 131073, 262299, 1048593)
        expected = {}
        (self.base / "neighbor/hidden").write_bytes(b"never follow links")
        for label in ("Z", "A"):
            tree = self.base / label.lower()
            (tree / "data/deep").mkdir(parents=True)
            (tree / "ignored").mkdir()
            (tree / "ignored/ignore").write_bytes(b"unselected")
            (tree / "unselected.tmp").write_bytes(b"unselected")
            (tree / "cycle").symlink_to(".")
            (tree / "link").symlink_to("../neighbor")
            os.mkfifo(tree / "pipe")
            for i in reversed(range(len(sizes))):
                path = f"data/deep/{i:03}"
                data = bytes([ord(label) + i]) * sizes[i]
                (tree / path).write_bytes(data)
                expected[label, path] = (len(data), hashlib.sha256(data).hexdigest())
            os.link(tree / "data/deep/005", tree / "hardlink")
            expected[label, "hardlink"] = expected[label, "data/deep/005"]
        return expected

    def test_snapshot_is_canonical_at_all_worker_counts(self):
        expected = self.populate()
        baseline = self.cli(*self.snapshot, "--stats")
        header, *rows = records(baseline.stdout)
        self.assertEqual(header["entries"], len(expected) + 10)
        self.assertEqual({(r["root"], r["path"]): (r["size"], r["sha256"])
                          for r in rows if r["kind"] == "file"}, expected)
        self.assertEqual(sum(r["kind"] == "symlink" for r in rows), 4)
        self.assertEqual(sum(r["kind"] == "fifo" for r in rows), 2)
        metrics, = self.normalize(baseline.stderr)
        self.assertEqual(metrics["hashed_files"], len(expected))
        self.assertEqual(metrics["bytes_hashed"], sum(size for size, _ in expected.values()))
        self.assertEqual((metrics["roots"], metrics["directories"], metrics["excluded"]),
                         (2, 6, 4))
        for jobs in ("1", "2", "4", "32", "4"):
            with self.subTest(jobs=jobs):
                result = self.cli(*self.snapshot, "--jobs", jobs, "--stats")
                self.assertEqual(result.stdout, baseline.stdout)
                self.assertEqual(self.normalize(result.stderr), [metrics])
        saved = self.cli(*self.snapshot, "--jobs=8", "--output", "saved", "--stats")
        self.assertEqual(saved.stdout, b"")
        self.assertEqual((self.base / "saved").read_bytes(), baseline.stdout)
        self.assertEqual(self.normalize(saved.stderr), [metrics])
        self.cli("verify", "saved")

    def test_check_after_rewrites_and_renames(self):
        self.populate()
        self.cli(*self.snapshot, "--jobs", "4", "--output", "old")
        for name in ("a", "z"):
            tree = self.base / name
            file = tree / "data/deep/004"
            stamp = file.stat()
            file.write_bytes(name.encode() * stamp.st_size)
            os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            (tree / "data/deep/007").rename(tree / "renamed")
            (tree / "data/deep/003").unlink()
            (tree / "fresh").write_bytes(b"added")
        self.cli(*self.snapshot, "--output", "new")
        for flags in ((), ("--moves",), ("--moves", "--summary")):
            reference = self.cli("diff", "old", "new", *flags).stdout
            self.assertTrue(reference)
            check = ("check", "old", *self.roots, *flags, "--stats")
            base = self.cli(*check, "--jobs", "1", status=1)
            self.assertEqual(base.stdout, reference)
            for count in ("4", "32"):
                result = self.cli(*check, "--jobs", count, status=1)
                self.assertEqual(result.stdout, reference)
                self.assertEqual(self.normalize(result.stderr), self.normalize(base.stderr))
        self.assertEqual(self.cli("check", "new", *self.roots, "--jobs", "4").stdout, b"")

    def test_watch_live_changes_forced_refresh_and_checkpoint(self):
        for name in ("a", "z"):
            tree = self.base / name
            (tree / "dir").mkdir()
            for i in range(5):
                (tree / "dir" / str(i)).write_bytes(bytes([i]) * 8192)
        target = self.base / "z/dir/2"
        self.cli(*self.snapshot, "--output", "before")
        observations = []
        for count in ("1", "4"):
            target.write_bytes(b"\x02" * 8192)
            destination = "settled-" + count
            args = ("watch", *self.roots, "--from", "before", "--checkpoint", destination,
                    "--hash-cache", "--rehash-every", "3", "--stats", "--jobs", count,
                    "--interval-ms", "125", "--debounce-ms", "0", "--scans", "5")
            p = subprocess.Popen([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            lines = []
            try:
                for scan in range(1, 6):
                    self.assertTrue(select.select([p.stderr], [], [], 5)[0], "missing scan")
                    line = p.stderr.readline()
                    self.assertTrue(line, f"watch stopped before scan {scan}")
                    self.assertEqual(json.loads(line)["scan"], scan)
                    lines.append(line)
                    if scan == 2:
                        stamp = target.stat()
                        target.write_bytes(b"M" * 8192)
                        os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                stdout, extra = p.communicate(timeout=5)
                self.assertEqual((p.returncode, extra), (0, b""))
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                p.stdout.close()
                p.stderr.close()
            rows = self.normalize(b"".join(lines))
            self.assertEqual([(r["hashed_files"], r["cache_hits"]) for r in rows],
                             [(10, 0), (0, 10), (1, 9), (10, 0), (0, 10)])
            self.assertEqual([r["bytes_hashed"] for r in rows], [81920, 0, 8192, 81920, 0])
            event, = records(stdout)
            self.assertEqual((event["scan"], event["root"], event["path"], event["event"]),
                             (3, "Z", "dir/2", "modified"))
            self.assertEqual(event["after"]["sha256"], hashlib.sha256(b"M" * 8192).hexdigest())
            final = (self.base / destination).read_bytes()
            self.assertEqual(final, self.cli(*self.snapshot).stdout)
            observations.append((rows, stdout, final))
        self.assertEqual(observations[0], observations[1])

    def test_descriptor_queue_stays_bounded(self):
        # Hundreds of paths must fit in a child with room for 2N hash fds
        # plus 24 for standard streams, roots, directory depth and overhead.
        folder = self.base / "a/files"
        folder.mkdir()
        for i in range(512):
            (folder / f"f-{i:03}").write_bytes(bytes([i % 256]) * (65536 if i % 8 == 0 else 15))
        args = (*self.snapshot, "--stats")
        reference = self.cli(*args)
        for count in (2, 8, 32):
            # GCC UBSan probes can use two descriptors per concurrent
            # virtual-call check. Keep the ordinary release cap strict.
            limit = count * 2 + 24 + (2 * count if INSTRUMENTED else 0)

            def cap_descriptors():
                resource.setrlimit(resource.RLIMIT_NOFILE, (limit, limit))

            result = self.cli(*args, "--jobs", str(count), preexec_fn=cap_descriptors)
            self.assertEqual(result.stdout, reference.stdout)
            self.assertEqual(self.normalize(result.stderr), self.normalize(reference.stderr))

    def test_failures_leave_no_partial_output(self):
        self.populate()
        # Late failure after work on two real roots must not publish a partial result.
        (self.base / "bad-root").symlink_to("a")
        self.cli(*self.snapshot, "--root", "ZZ=bad-root", "--jobs", "4",
                 "--output", "rejected", status=2)
        self.assertFalse((self.base / "rejected").exists())
        out = self.base / "z/inside"
        with out.open("wb") as fd:
            self.cli(*self.snapshot, "--jobs", "8", stdout=fd, status=2)
        self.assertEqual(out.read_bytes(), b"")
        self.cli(*self.snapshot, "--jobs", "4", "--output", "z/ignored/nested", status=2)
        self.assertEqual(list((self.base / "z/ignored").iterdir()), [self.base / "z/ignored/ignore"])

    def test_invalid_arguments(self):
        self.cli(*self.snapshot, "--output", "saved")
        self.cli("delta", "saved", "saved", "--output", "delta")
        invalid = [(*self.snapshot, "--jobs", n) for n in
                   ("0", "-1", "33", "2.5", "all", "9999999999999999999999")]
        invalid.extend([
            (*self.snapshot, "--jobs"), (*self.snapshot, "--jobs", "2", "--jobs=3"),
            ("check", "saved", *self.roots, "--jobs", "0"),
            ("watch", *self.roots, "--scans", "1", "--jobs", "33"),
            ("verify", "saved", "--jobs", "2"),
            ("diff", "saved", "saved", "--jobs", "2"),
            ("history", "saved", "saved", "--jobs", "2"),
            ("delta", "saved", "saved", "--jobs", "2"),
            ("replay", "saved", "delta", "--jobs", "2"),
        ])
        for args in invalid:
            with self.subTest(args=args):
                self.cli(*args, status=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    if "--instrumented" in sys.argv:
        sys.argv.remove("--instrumented")
        INSTRUMENTED = True
    unittest.main(verbosity=2)
